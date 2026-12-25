#!/bin/bash
# Construye desde cero, en Ubuntu 24.04, los dos ficheros del ordenador en miniatura:
#   maquina.wasm     el RISC-V, sin importar ninguna función
#   arranque.bin.z   su memoria justo después de arrancar Linux (todos los casos empiezan de aquí)
# Fuentes: Linux, musl y busybox de Ubuntu (GPL-2.0, MIT y GPL-2.0), con su huella. Dos construcciones deben dar lo mismo.
# Uso: construir.sh CARPETA_DE_TRABAJO     (necesita root para apt y unos 3 GB; tarda unos 3 minutos)
set -euo pipefail
export LC_ALL=C TZ=UTC
AQUI=$(cd "$(dirname "$0")" && pwd); T=$(mkdir -p "$1" && cd "$1" && pwd)
export SOURCE_DATE_EPOCH=1767225600 KBUILD_BUILD_TIMESTAMP='2026-01-01' KBUILD_BUILD_USER=nint KBUILD_BUILD_HOST=nint
LINUX=6.8.0-163.163
if [ "${SIN_APT:-}" = "" ]; then
  apt-get install -y -qq gcc-riscv64-linux-gnu gcc-riscv64-unknown-elf flex bison bc device-tree-compiler "linux-source-6.8.0=$LINUX" >/dev/null
fi
cd "$T"; S=$T/sys; mkdir -p "$S"
baja() { [ -f "$2" ] || curl -fsSL -o "$2" "https://archive.ubuntu.com/ubuntu/pool/$1/$2"; echo "$3  $2" | sha256sum -c --quiet; }
baja universe/m/musl musl_1.2.4.orig.tar.gz 7a35eae33d5372a7c0da1188de798726f68825513b7ae3ebe97aaaa52114f039
baja main/b/busybox busybox_1.36.1.orig.tar.bz2 b8cc24c9574d809e7279c3be349795c5d5ceb6fdf19ca709f80cde50e47de314
echo "8c8a03b42689f3d1f4815524d113e6f91493cd25df2a68a72bf33fa0808b3841  /usr/src/linux-source-6.8.0/linux-source-6.8.0.tar.bz2" | sha256sum -c --quiet
rm -rf musl-1.2.4 busybox-1.36.1 linux-source-6.8.0
tar xzf musl_1.2.4.orig.tar.gz; tar xjf busybox_1.36.1.orig.tar.bz2; tar xjf /usr/src/linux-source-6.8.0/linux-source-6.8.0.tar.bz2

echo "== musl"
(cd musl-1.2.4 && CC="riscv64-unknown-elf-gcc -march=rv64imac_zicsr_zifencei -mabi=lp64" CROSS_COMPILE=riscv64-unknown-elf- \
  ./configure --target=riscv64 --disable-shared --prefix="$S" >c.log 2>&1 && make -j"$(nproc)" >m.log 2>&1 && make install >i.log 2>&1)
(cd linux-source-6.8.0 && make ARCH=riscv CROSS_COMPILE=riscv64-linux-gnu- INSTALL_HDR_PATH="$S" headers_install >h.log 2>&1)
cat > "$S/cc" <<F
#!/bin/sh
# Compilador de los programas de dentro: rv64imac con musl; de la biblioteca de gcc, solo libgcc.
B="-march=rv64imac_zicsr_zifencei -mabi=lp64 -mcmodel=medany -nostdinc -isystem $S/include -isystem \$(riscv64-unknown-elf-gcc -print-file-name=include) -D__linux__ -D__linux -D__unix__ -Dlinux"
for a; do case "\$a" in -c|-S|-E|-M|-MM|-r|-Wl,-r) exec riscv64-unknown-elf-gcc \$B "\$@";; esac; done
exec riscv64-unknown-elf-gcc \$B -static -nostdlib -nostartfiles -L$S/lib $S/lib/crt1.o $S/lib/crti.o "\$@" -Wl,--start-group -lc -lgcc -Wl,--end-group $S/lib/crtn.o
F
chmod +x "$S/cc"

echo "== programas"
"$S/cc" -Os -s -Wall -Wno-unused-result -o agente "$AQUI/dentro/agente.c"
mkdir -p bin; for t in ar nm objcopy objdump strip ranlib ld as; do ln -sf "/usr/bin/riscv64-unknown-elf-$t" "bin/rv-$t"; done; ln -sf "$S/cc" bin/rv-gcc
(export PATH=$T/bin:$PATH; cd busybox-1.36.1; cp "$AQUI/dentro/busybox.config" .config; make -j"$(nproc)" >b.log 2>&1; make busybox.links >/dev/null 2>&1)
printf 'root:x:0:0::/:/bin/sh\nai:x:1000:1000::/srv:/bin/sh\n' > passwd; printf 'root:x:0:\nai:x:1000:\n' > group
{ echo "dir /bin 0755 0 0"; echo "dir /etc 0755 0 0"; echo "file /init $T/agente 0755 0 0"
  echo "file /bin/busybox $T/busybox-1.36.1/busybox 0755 0 0"
  sed 's#.*/##' busybox-1.36.1/busybox.links | sort -u | grep -v '^busybox$' | while read -r a; do echo "slink /bin/$a busybox 0777 0 0"; done
  echo "file /etc/passwd $T/passwd 0644 0 0"; echo "file /etc/group $T/group 0644 0 0"; } > initramfs.txt

echo "== Linux"
(cd linux-source-6.8.0; export ARCH=riscv CROSS_COMPILE=riscv64-linux-gnu-
  make tinyconfig >/dev/null 2>&1; ./scripts/kconfig/merge_config.sh -m .config "$AQUI/dentro/linux.config" >/dev/null 2>&1
  ./scripts/config --set-str INITRAMFS_SOURCE "$T/initramfs.txt"; make olddefconfig >/dev/null 2>&1
  echo 0 > .version; make -j"$(nproc)" Image >k.log 2>&1)
dtc -q -O dtb -o maquina.dtb "$AQUI/dentro/maquina.dts"

echo "== máquina"
(cd "$AQUI"; RUSTFLAGS="-C link-arg=--no-entry -C link-arg=--max-memory=68812800 --remap-path-prefix=$AQUI=." CARGO_TARGET_DIR="$T/target" cargo build --release --locked --target wasm32-unknown-unknown 2>&1 | grep -E '^(error|warning)' -A6 || true)
mkdir -p salida; cp "$T/target/wasm32-unknown-unknown/release/maquina.wasm" salida/
python3 "$AQUI/../../nint_caja.py" arrancar salida/maquina.wasm linux-source-6.8.0/arch/riscv/boot/Image maquina.dtb salida/arranque.bin.z
(cd salida; sha256sum maquina.wasm arranque.bin.z; ls -l)
