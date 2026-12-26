//! El ordenador en miniatura donde una IA ejecuta programas de verdad: un RISC-V de 64 bits (rv64imac, Sv39, un núcleo)
//! con 64 MB de memoria, sin disco, sin red y sin reloj de fuera.
//!
//! Se compila a WebAssembly SIN importar ninguna función: no hay por dónde pedirle nada al equipo del dueño. Quien lo
//! usa solo puede escribir una petición en el buzón, dejarlo correr un número de instrucciones y leer la respuesta.
//! Todo sale de la memoria de arranque y de las peticiones: el tiempo es el número de instrucciones y no hay azar ni
//! coma flotante, así que otro equipo que repita las mismas peticiones obtiene lo mismo, byte a byte.
#![no_std]
#![allow(static_mut_refs)]

#[panic_handler]
fn panico(_: &core::panic::PanicInfo) -> ! {
    core::arch::wasm32::unreachable()
}

pub const RAM: usize = 64 << 20;
const BASE: u64 = 0x8000_0000;
const NUCLEO: usize = 0x20_0000; // el núcleo de Linux, a 2 MB del principio
const DTB: usize = RAM - 0x1_0000;
const TIMBRE: u64 = 0x1000_0000; // escribir aquí = «ya he terminado» (solo lo alcanza el administrador de dentro)
const BUZON: u64 = 0x1001_0000;
const BUZON_N: usize = 0x4_0000;
const CONSOLA_N: usize = 0x1_0000;
const POR_TIC: u64 = 2; // instrucciones por tic del reloj (10 MHz): un segundo de dentro son 20 millones

// Por qué se paró correr()
const SIGUE: u32 = 0; // se acabaron las instrucciones
const ATIENDE: u32 = 1; // ha tocado el timbre
const APAGADA: u32 = 2; // se apagó, falló el núcleo o se quedó sin nada que esperar

const TOCADO: u64 = u64::MAX; // no es un fallo: guardar() ha tocado el timbre
const TLB: usize = 256;

#[repr(C)]
struct Maquina {
    x: [u64; 32],
    pc: u64,
    usuario: bool,
    satp: u64,
    sstatus: u64,
    sie: u64,
    stvec: u64,
    sscratch: u64,
    sepc: u64,
    scause: u64,
    stval: u64,
    scounteren: u64,
    ssip: bool,
    alarma: u64,
    ciclo: u64,
    hechas: u64,
    reserva: u64,
    generacion: u64,
    parada: u32,
    consola: usize,
    tlb: [[(u64, usize); TLB]; 3], // leer, escribir, ejecutar
}

const SIE: u64 = 1 << 1;
const SPIE: u64 = 1 << 5;
const SPP: u64 = 1 << 8;
const SUM: u64 = 1 << 18;
const MXR: u64 = 1 << 19;

static mut MEM: [u8; RAM] = [0; RAM];
static mut CORREO: [u8; BUZON_N] = [0; BUZON_N];
static mut CONSOLA: [u8; CONSOLA_N] = [0; CONSOLA_N];
static mut CORTAS: [u32; 65536] = [0; 65536]; // instrucciones de 16 bits, ya convertidas a su forma de 32
static mut M: Maquina = Maquina {
    x: [0; 32], pc: 0, usuario: false, satp: 0, sstatus: 0, sie: 0, stvec: 0, sscratch: 0, sepc: 0, scause: 0, stval: 0,
    scounteren: 0, ssip: false, alarma: u64::MAX, ciclo: 0, hechas: 0, reserva: u64::MAX, generacion: 1, parada: SIGUE,
    consola: 0, tlb: [[(0, 0); TLB]; 3],
};

struct Fallo(u64, u64); // causa, dirección
type R<T> = Result<T, Fallo>;

const LEER: usize = 0;
const ESCRIBIR: usize = 1;
const EJECUTAR: usize = 2;
const FALLO_PAGINA: [u64; 3] = [13, 15, 12];
const FALLO_ACCESO: [u64; 3] = [5, 7, 1];
const FUERA: usize = usize::MAX;

macro_rules! lee {
    ($m:expr, $o:expr, $t:ty) => {{
        const N: usize = core::mem::size_of::<$t>();
        let mut b = [0u8; N];
        b.copy_from_slice(&$m[$o..$o + N]);
        <$t>::from_le_bytes(b)
    }};
}

fn sx(v: u32, bits: u32) -> u64 {
    (((v << (32 - bits)) as i32) >> (32 - bits)) as i64 as u64
}

impl Maquina {
    fn olvidar_paginas(&mut self) {
        self.generacion += 1;
        if self.generacion == 512 {
            self.tlb = [[(0, 0); TLB]; 3];
            self.generacion = 1;
        }
    }

    /// Dirección virtual -> física, con los permisos de la página.
    fn traducir(&mut self, ram: &mut [u8; RAM], va: u64, modo: usize) -> R<u64> {
        if self.satp >> 60 == 0 {
            return Ok(va);
        }
        let mal = Fallo(FALLO_PAGINA[modo], va);
        if ((va as i64) << 25 >> 25) as u64 != va {
            return Err(mal);
        }
        let mut tabla = (self.satp & 0xfff_ffff_ffff) << 12;
        for nivel in (0..3u32).rev() {
            let dir = tabla + ((va >> (12 + 9 * nivel)) & 511) * 8;
            let o = dir.wrapping_sub(BASE);
            if o > (RAM - 8) as u64 {
                return Err(Fallo(FALLO_ACCESO[modo], va));
            }
            let mut pte = lee!(ram, o as usize, u64);
            if pte & 1 == 0 || pte & 6 == 4 || pte >> 54 != 0 {
                return Err(mal);
            }
            let sig = ((pte >> 10) & 0xfff_ffff_ffff) << 12;
            if pte & 0xe == 0 {
                tabla = sig;
                continue;
            }
            let permiso = match modo {
                LEER => pte & 2 != 0 || (self.sstatus & MXR != 0 && pte & 8 != 0),
                ESCRIBIR => pte & 4 != 0,
                _ => pte & 8 != 0,
            };
            let de_usuario = pte & 16 != 0;
            let dueno = if self.usuario { de_usuario } else { !de_usuario || (modo != EJECUTAR && self.sstatus & SUM != 0) };
            let resto = (1u64 << (12 + 9 * nivel)) - 1;
            if !permiso || !dueno || sig & resto != 0 {
                return Err(mal);
            }
            let nueva = pte | 0x40 | if modo == ESCRIBIR { 0x80 } else { 0 };
            if nueva != pte {
                pte = nueva;
                ram[o as usize..o as usize + 8].copy_from_slice(&pte.to_le_bytes());
            }
            return Ok(sig | (va & resto));
        }
        Err(mal)
    }

    #[inline(always)]
    fn etiqueta(&self, va: u64) -> u64 {
        let ctx = self.usuario as u64 | (self.sstatus >> 17 & 2) | (self.sstatus >> 17 & 4);
        (va & !0xfff) | self.generacion << 3 | ctx
    }

    /// Posición en la memoria de la página de `va`, o FUERA si no es memoria (el buzón); en ese caso, la dirección física.
    #[inline(always)]
    fn pagina(&mut self, ram: &mut [u8; RAM], va: u64, modo: usize) -> R<usize> {
        let e = self.tlb[modo][(va >> 12) as usize & (TLB - 1)];
        if e.0 == self.etiqueta(va) {
            return Ok(e.1 + (va & 0xfff) as usize);
        }
        self.pagina_lenta(ram, va, modo)
    }

    #[inline(never)]
    fn pagina_lenta(&mut self, ram: &mut [u8; RAM], va: u64, modo: usize) -> R<usize> {
        let pa = self.traducir(ram, va, modo)?;
        let o = pa.wrapping_sub(BASE);
        if o < RAM as u64 {
            self.tlb[modo][(va >> 12) as usize & (TLB - 1)] = (self.etiqueta(va), o as usize & !0xfff);
            return Ok(o as usize);
        }
        if modo != EJECUTAR && ((TIMBRE..TIMBRE + 0x1000).contains(&pa) || (BUZON..BUZON + BUZON_N as u64).contains(&pa)) {
            return Ok(FUERA - (pa - TIMBRE) as usize);
        }
        Err(Fallo(FALLO_ACCESO[modo], va))
    }

    #[inline(always)]
    fn cargar(&mut self, ram: &mut [u8; RAM], va: u64, n: usize) -> R<u64> {
        if (va & 0xfff) as usize + n <= 4096 {
            let o = self.pagina(ram, va, LEER)?;
            if o < RAM {
                return Ok(match n {
                    1 => ram[o] as u64,
                    2 => lee!(ram, o, u16) as u64,
                    4 => lee!(ram, o, u32) as u64,
                    _ => lee!(ram, o, u64),
                });
            }
        }
        self.cargar_lento(ram, va, n)
    }

    #[inline(never)]
    fn cargar_lento(&mut self, ram: &mut [u8; RAM], va: u64, n: usize) -> R<u64> {
        let mut v = 0u64;
        for i in 0..n {
            let o = self.pagina(ram, va.wrapping_add(i as u64), LEER)?;
            let b = if o < RAM { ram[o] } else { unsafe { CORREO.get((FUERA - o).wrapping_sub(0x1_0000)).copied().unwrap_or(0) } };
            v |= (b as u64) << (8 * i);
        }
        Ok(v)
    }

    #[inline(always)]
    fn guardar(&mut self, ram: &mut [u8; RAM], va: u64, n: usize, v: u64) -> R<()> {
        if (va & 0xfff) as usize + n <= 4096 {
            let o = self.pagina(ram, va, ESCRIBIR)?;
            if o < RAM {
                ram[o..o + n].copy_from_slice(&v.to_le_bytes()[..n]);
                return Ok(());
            }
        }
        self.guardar_lento(ram, va, n, v)
    }

    #[inline(never)]
    fn guardar_lento(&mut self, ram: &mut [u8; RAM], va: u64, n: usize, v: u64) -> R<()> {
        self.pagina(ram, va.wrapping_add(n as u64 - 1), ESCRIBIR)?; // si falla la segunda página, no se escribe nada
        for i in 0..n {
            let o = self.pagina(ram, va.wrapping_add(i as u64), ESCRIBIR)?;
            let b = (v >> (8 * i)) as u8;
            if o < RAM {
                ram[o] = b;
            } else if let Some(p) = unsafe { CORREO.get_mut((FUERA - o).wrapping_sub(0x1_0000)) } {
                *p = b;
            } else {
                self.parada = ATIENDE;
            }
        }
        if self.parada == ATIENDE {
            return Err(Fallo(TOCADO, 0));
        }
        Ok(())
    }

    fn trampa(&mut self, causa: u64, valor: u64) {
        self.scause = causa;
        self.stval = valor;
        self.sepc = self.pc;
        let s = self.sstatus;
        self.sstatus = (s & !(SIE | SPIE | SPP)) | if s & SIE != 0 { SPIE } else { 0 } | if self.usuario { 0 } else { SPP };
        self.usuario = false;
        self.pc = (self.stvec & !3) + if causa >> 63 != 0 && self.stvec & 1 != 0 { 4 * (causa & 63) } else { 0 };
    }

    fn pendientes(&self) -> u64 {
        (self.ssip as u64) << 1 | ((self.ciclo / POR_TIC >= self.alarma) as u64) << 5
    }

    fn csr(&self, n: u32) -> Option<u64> {
        Some(match n {
            0x100 => self.sstatus | 2 << 32,
            0x104 => self.sie,
            0x105 => self.stvec,
            0x106 => self.scounteren,
            0x10a => 0,
            0x140 => self.sscratch,
            0x141 => self.sepc,
            0x142 => self.scause,
            0x143 => self.stval,
            0x144 => self.pendientes(),
            0x180 => self.satp,
            0xc00 | 0xc02 => self.ciclo,
            0xc01 => self.ciclo / POR_TIC,
            _ => return None,
        })
    }

    fn poner_csr(&mut self, n: u32, v: u64) -> bool {
        match n {
            0x100 => self.sstatus = v & (SIE | SPIE | SPP | SUM | MXR),
            0x104 => self.sie = v & 0x222,
            0x105 => self.stvec = v,
            0x106 => self.scounteren = v,
            0x10a => {}
            0x140 => self.sscratch = v,
            0x141 => self.sepc = v & !1,
            0x142 => self.scause = v,
            0x143 => self.stval = v,
            0x144 => self.ssip = v & 2 != 0,
            0x180 => {
                if matches!(v >> 60, 0 | 8) {
                    self.satp = v & !(0xffff << 44); // sin ASID: cada cambio olvida las páginas
                    self.olvidar_paginas();
                }
            }
            _ => return false,
        }
        true
    }

    fn escribir_consola(&mut self, b: u8) {
        if self.consola < CONSOLA_N {
            unsafe { CONSOLA[self.consola] = b };
            self.consola += 1;
        }
    }

    /// Lo que el núcleo de Linux le pide a la placa: reloj, consola y apagado. Nada más existe.
    fn sbi(&mut self, ram: &mut [u8; RAM]) {
        let (ext, fun, a0, a1) = (self.x[17], self.x[16], self.x[10], self.x[11]);
        let (error, valor): (i64, u64) = match (ext, fun) {
            (0x10, 0) => (0, 2 << 24),
            (0x10, 3) => (0, matches!(a0, 0x10 | 0x5449_4d45 | 0x4442_434e | 0x5352_5354) as u64),
            (0x10, 1..=6) => (0, 0),
            (0x5449_4d45, 0) => {
                self.alarma = a0;
                (0, 0)
            }
            (0x4442_434e, 0) => {
                let o = a1.wrapping_sub(BASE);
                let n = a0.min(4096);
                if o < RAM as u64 && n <= RAM as u64 - o {
                    for i in 0..n {
                        self.escribir_consola(ram[(o + i) as usize]);
                    }
                    (0, n)
                } else {
                    (-3, 0)
                }
            }
            (0x4442_434e, 1) => (0, 0),
            (0x4442_434e, 2) => {
                self.escribir_consola(a0 as u8);
                (0, 0)
            }
            (0x5352_5354, 0) => {
                self.parada = APAGADA;
                (0, 0)
            }
            _ => (-2, 0),
        };
        self.x[10] = error as u64;
        self.x[11] = valor;
    }

    /// Ejecuta como mucho `max` instrucciones.
    fn correr(&mut self, ram: &mut [u8; RAM], max: u64) -> u32 {
        if self.parada == APAGADA {
            return APAGADA;
        }
        self.parada = SIGUE;
        let fin = self.hechas.saturating_add(max);
        while self.hechas < fin {
            // interrupciones
            let p = self.pendientes() & self.sie;
            if p != 0 && (self.usuario || self.sstatus & SIE != 0) {
                self.trampa(1 << 63 | if p & 2 != 0 { 1 } else { 5 }, 0);
            }
            // hasta la próxima alarma, o un rato si ya ha sonado y está tapada
            let falta = self.alarma.saturating_mul(POR_TIC).saturating_sub(self.ciclo);
            let tramo = if falta == 0 { 4096 } else { falta }.min(fin - self.hechas);
            let tope = self.ciclo + tramo;
            let antes = self.ciclo;
            let r = self.tramo(ram, tope);
            self.hechas += self.ciclo - antes;
            match r {
                Ok(true) => {
                    // wfi: el reloj salta a la próxima alarma sin gastar instrucciones
                    if self.pendientes() & self.sie == 0 {
                        if self.alarma == u64::MAX || self.sie & 32 == 0 {
                            self.parada = APAGADA;
                        } else {
                            self.ciclo = self.ciclo.max(self.alarma.saturating_mul(POR_TIC));
                        }
                    }
                }
                Ok(false) => {}
                Err(Fallo(causa, valor)) => {
                    self.hechas += 1;
                    self.ciclo += 1;
                    self.trampa(causa, valor)
                }
            }
            if self.parada != SIGUE {
                return self.parada;
            }
        }
        SIGUE
    }

    /// El intérprete. Vuelve al llegar a `tope`, con un fallo, con wfi (true) o cuando cambia algo de las interrupciones.
    /// El contador y la dirección van en variables sueltas (se guardan al salir): en modo intérprete ahorra mucho.
    fn tramo(&mut self, ram: &mut [u8; RAM], tope: u64) -> R<bool> {
        let (mut pc, mut c) = (self.pc, self.ciclo);
        macro_rules! t {
            ($e:expr) => {
                match $e {
                    Ok(v) => v,
                    Err(f) => break Err(f),
                }
            };
        }
        let mut pag = 1u64; // página de código en curso; 1 = ninguna
        let mut pag_o = 0usize;
        let r = loop {
            if c >= tope {
                break Ok(false);
            }
            if pc & !0xfff != pag {
                pag_o = t!(self.pagina(ram, pc, EJECUTAR)) & !0xfff;
                pag = pc & !0xfff;
            }
            let d = (pc & 0xffe) as usize;
            let mut i = if d < 4094 {
                lee!(ram, pag_o + d, u32)
            } else {
                let baja = lee!(ram, pag_o + d, u16) as u32;
                if baja & 3 == 3 {
                    let o = t!(self.pagina(ram, pc.wrapping_add(2), EJECUTAR));
                    baja | (lee!(ram, o, u16) as u32) << 16
                } else {
                    baja
                }
            };
            let mut sigue = pc.wrapping_add(4);
            if i & 3 != 3 {
                let corta = i & 0xffff;
                i = unsafe { CORTAS[corta as usize] };
                if i == 0 {
                    break Err(Fallo(2, corta as u64));
                }
                sigue = pc.wrapping_add(2);
            }
            let rd = (i >> 7 & 31) as usize;
            let f3 = i >> 12 & 7;
            let a = self.x[(i >> 15 & 31) as usize];
            let b = self.x[(i >> 20 & 31) as usize];
            let imm_i = ((i as i32) >> 20) as i64 as u64;
            let v: u64 = match i & 0x7f {
                0x13 => match f3 {
                    0 => a.wrapping_add(imm_i),
                    1 if i >> 26 == 0 => a << (i >> 20 & 63),
                    2 => ((a as i64) < imm_i as i64) as u64,
                    3 => (a < imm_i) as u64,
                    4 => a ^ imm_i,
                    5 if i >> 26 == 0 => a >> (i >> 20 & 63),
                    5 if i >> 26 == 16 => ((a as i64) >> (i >> 20 & 63)) as u64,
                    6 => a | imm_i,
                    7 => a & imm_i,
                    _ => break Err(Fallo(2, i as u64)),
                },
                0x03 => {
                    let va = a.wrapping_add(imm_i);
                    match f3 {
                        0 => t!(self.cargar(ram, va, 1)) as i8 as i64 as u64,
                        1 => t!(self.cargar(ram, va, 2)) as i16 as i64 as u64,
                        2 => t!(self.cargar(ram, va, 4)) as i32 as i64 as u64,
                        3 => t!(self.cargar(ram, va, 8)),
                        4 => t!(self.cargar(ram, va, 1)),
                        5 => t!(self.cargar(ram, va, 2)),
                        6 => t!(self.cargar(ram, va, 4)),
                        _ => break Err(Fallo(2, i as u64)),
                    }
                }
                0x23 => {
                    let va = a.wrapping_add((((i as i32) >> 25 << 5) as u32 | i >> 7 & 31) as i32 as i64 as u64);
                    let r = match f3 {
                        0 => self.guardar(ram, va, 1, b),
                        1 => self.guardar(ram, va, 2, b),
                        2 => self.guardar(ram, va, 4, b),
                        3 => self.guardar(ram, va, 8, b),
                        _ => Err(Fallo(2, i as u64)),
                    };
                    if let Err(f) = r {
                        if f.0 != TOCADO {
                            break Err(f);
                        }
                        pc = sigue;
                        c += 1;
                        break Ok(false);
                    }
                    pc = sigue;
                    c += 1;
                    continue;
                }
                0x63 => {
                    let si = match f3 {
                        0 => a == b,
                        1 => a != b,
                        4 => (a as i64) < b as i64,
                        5 => a as i64 >= b as i64,
                        6 => a < b,
                        7 => a >= b,
                        _ => break Err(Fallo(2, i as u64)),
                    };
                    pc = if si {
                        pc.wrapping_add(((i as i32) >> 31 << 12) as i64 as u64 | ((i >> 7 & 1) << 11 | (i >> 25 & 63) << 5 | (i >> 8 & 15) << 1) as u64)
                    } else {
                        sigue
                    };
                    c += 1;
                    continue;
                }
                0x33 => match (i >> 25, f3) {
                    (0, 0) => a.wrapping_add(b),
                    (0x20, 0) => a.wrapping_sub(b),
                    (0, 1) => a << (b & 63),
                    (0, 2) => ((a as i64) < b as i64) as u64,
                    (0, 3) => (a < b) as u64,
                    (0, 4) => a ^ b,
                    (0, 5) => a >> (b & 63),
                    (0x20, 5) => ((a as i64) >> (b & 63)) as u64,
                    (0, 6) => a | b,
                    (0, 7) => a & b,
                    (1, 0) => a.wrapping_mul(b),
                    (1, 1) => ((a as i64 as i128 * b as i64 as i128) >> 64) as u64,
                    (1, 2) => ((a as i64 as i128).wrapping_mul(b as i128) >> 64) as u64,
                    (1, 3) => ((a as u128 * b as u128) >> 64) as u64,
                    (1, 4) => if b == 0 { u64::MAX } else { (a as i64).wrapping_div(b as i64) as u64 },
                    (1, 5) => if b == 0 { u64::MAX } else { a / b },
                    (1, 6) => if b == 0 { a } else { (a as i64).wrapping_rem(b as i64) as u64 },
                    (1, 7) => if b == 0 { a } else { a % b },
                    _ => break Err(Fallo(2, i as u64)),
                },
                0x1b => match f3 {
                    0 => a.wrapping_add(imm_i) as i32 as i64 as u64,
                    1 if i >> 25 == 0 => ((a as u32) << (i >> 20 & 31)) as i32 as i64 as u64,
                    5 if i >> 25 == 0 => ((a as u32) >> (i >> 20 & 31)) as i32 as i64 as u64,
                    5 if i >> 25 == 0x20 => ((a as i32) >> (i >> 20 & 31)) as i64 as u64,
                    _ => break Err(Fallo(2, i as u64)),
                },
                0x3b => {
                    let (a, b) = (a as u32, b as u32);
                    (match (i >> 25, f3) {
                        (0, 0) => a.wrapping_add(b),
                        (0x20, 0) => a.wrapping_sub(b),
                        (0, 1) => a << (b & 31),
                        (0, 5) => a >> (b & 31),
                        (0x20, 5) => ((a as i32) >> (b & 31)) as u32,
                        (1, 0) => a.wrapping_mul(b),
                        (1, 4) => if b == 0 { u32::MAX } else { (a as i32).wrapping_div(b as i32) as u32 },
                        (1, 5) => if b == 0 { u32::MAX } else { a / b },
                        (1, 6) => if b == 0 { a } else { (a as i32).wrapping_rem(b as i32) as u32 },
                        (1, 7) => if b == 0 { a } else { a % b },
                        _ => break Err(Fallo(2, i as u64)),
                    }) as i32 as i64 as u64
                }
                0x37 => (i & !0xfff) as i32 as i64 as u64,
                0x17 => pc.wrapping_add((i & !0xfff) as i32 as i64 as u64),
                0x6f => {
                    pc = pc.wrapping_add(((i as i32) >> 31 << 20) as i64 as u64 | (i & 0xf_f000 | (i >> 20 & 1) << 11 | (i >> 21 & 0x3ff) << 1) as u64);
                    if rd != 0 {
                        self.x[rd] = sigue;
                    }
                    c += 1;
                    continue;
                }
                0x67 if f3 == 0 => {
                    pc = a.wrapping_add(imm_i) & !1;
                    if rd != 0 {
                        self.x[rd] = sigue;
                    }
                    c += 1;
                    continue;
                }
                0x0f if f3 < 2 => {
                    pc = sigue;
                    c += 1;
                    pag = 1;
                    continue;
                }
                0x2f if f3 == 2 || f3 == 3 => t!(self.atomica(ram, i, f3, a, b)),
                0x73 => {
                    if f3 == 0 {
                        (self.pc, self.ciclo) = (pc, c + 1);
                        let r = self.sistema(ram, i, sigue);
                        pc = self.pc;
                        c += r.is_ok() as u64;
                        break r;
                    }
                    let (n, op) = (i >> 20, if f3 & 4 != 0 { (i >> 15 & 31) as u64 } else { a });
                    let escribe = f3 & 3 == 1 || i >> 15 & 31 != 0;
                    if self.usuario && (n < 0xc00 || self.scounteren >> (n & 31) & 1 == 0) || escribe && n >> 10 == 3 {
                        break Err(Fallo(2, i as u64));
                    }
                    self.ciclo = c;
                    let viejo = match self.csr(n) {
                        Some(v) => v,
                        None => break Err(Fallo(2, i as u64)),
                    };
                    if escribe {
                        let nuevo = match f3 & 3 {
                            1 => op,
                            2 => viejo | op,
                            3 => viejo & !op,
                            _ => break Err(Fallo(2, i as u64)),
                        };
                        if !self.poner_csr(n, nuevo) {
                            break Err(Fallo(2, i as u64));
                        }
                    }
                    if rd != 0 {
                        self.x[rd] = viejo;
                    }
                    pc = sigue;
                    c += 1;
                    if escribe && n != 0x140 {
                        break Ok(false);
                    }
                    continue;
                }
                _ => break Err(Fallo(2, i as u64)),
            };
            if rd != 0 {
                self.x[rd] = v;
            }
            pc = sigue;
            c += 1;
        };
        (self.pc, self.ciclo) = (pc, c);
        r
    }

    #[inline(never)]
    fn atomica(&mut self, ram: &mut [u8; RAM], i: u32, f3: u32, va: u64, b: u64) -> R<u64> {
        let n = if f3 == 2 { 4 } else { 8 };
        let ancho = |v: u64| if n == 4 { v as i32 as i64 as u64 } else { v };
        let op = i >> 27;
        if va & (n as u64 - 1) != 0 {
            return Err(Fallo(if op == 2 { 4 } else { 6 }, va));
        }
        if op == 2 {
            let v = ancho(self.cargar(ram, va, n)?);
            self.reserva = va;
            return Ok(v);
        }
        if op == 3 {
            let vale = self.reserva == va;
            self.reserva = u64::MAX;
            if vale {
                self.guardar(ram, va, n, b)?;
            }
            return Ok(!vale as u64);
        }
        if self.pagina(ram, va, ESCRIBIR)? >= RAM {
            return Err(Fallo(7, va)); // en el buzón no hay atómicas
        }
        let v = ancho(self.cargar(ram, va, n)?);
        let w = ancho(b);
        let nuevo = match op {
            0 => v.wrapping_add(w),
            1 => w,
            4 => v ^ w,
            8 => v | w,
            12 => v & w,
            16 => (v as i64).min(w as i64) as u64,
            20 => (v as i64).max(w as i64) as u64,
            24 => v.min(w),
            28 => v.max(w),
            _ => return Err(Fallo(2, i as u64)),
        };
        self.guardar(ram, va, n, nuevo)?;
        Ok(v)
    }

    #[inline(never)]
    fn sistema(&mut self, ram: &mut [u8; RAM], i: u32, sigue: u64) -> R<bool> {
        match i {
            0x73 if self.usuario => return Err(Fallo(8, 0)),
            0x73 => self.sbi(ram),
            0x0010_0073 => return Err(Fallo(3, self.pc)),
            _ if self.usuario => return Err(Fallo(2, i as u64)),
            0x1020_0073 => {
                let s = self.sstatus;
                self.usuario = s & SPP == 0;
                self.sstatus = (s & !(SIE | SPP)) | SPIE | if s & SPIE != 0 { SIE } else { 0 };
                self.pc = self.sepc;
                self.reserva = u64::MAX;
                return Ok(false);
            }
            0x1050_0073 => {
                self.pc = sigue;
                return Ok(true);
            }
            _ if i >> 25 == 9 => self.olvidar_paginas(),
            _ => return Err(Fallo(2, i as u64)),
        }
        self.pc = sigue;
        Ok(false)
    }
}

/// Convierte una instrucción de 16 bits en la de 32 que hace lo mismo. 0 = no existe.
fn larga(c: u32) -> u32 {
    let b = |hi: u32, lo: u32, a: u32| ((c >> lo) & ((1 << (hi - lo + 1)) - 1)) << a;
    let (rd, rs2) = (b(11, 7, 0), b(6, 2, 0));
    let (p1, p2) = (b(9, 7, 0) + 8, b(4, 2, 0) + 8);
    let imm6 = sx(b(12, 12, 5) | b(6, 2, 0), 6) as u32;
    let tipo_i = |imm: u32, rs1: u32, f3: u32, rd: u32, op: u32| (imm & 0xfff) << 20 | rs1 << 15 | f3 << 12 | rd << 7 | op;
    let tipo_s = |imm: u32, rs2: u32, rs1: u32, f3: u32| (imm >> 5 & 127) << 25 | rs2 << 20 | rs1 << 15 | f3 << 12 | (imm & 31) << 7 | 0x23;
    let tipo_r = |f7: u32, rs2: u32, rs1: u32, f3: u32, rd: u32, op: u32| f7 << 25 | rs2 << 20 | rs1 << 15 | f3 << 12 | rd << 7 | op;
    let salto = |rd: u32| {
        let s = sx(b(12, 12, 11) | b(11, 11, 4) | b(10, 9, 8) | b(8, 8, 10) | b(7, 7, 6) | b(6, 6, 7) | b(5, 3, 1) | b(2, 2, 5), 12) as u32;
        (s >> 20 & 1) << 31 | (s >> 1 & 0x3ff) << 21 | (s >> 11 & 1) << 20 | (s >> 12 & 0xff) << 12 | rd << 7 | 0x6f
    };
    let rama = |f3: u32| {
        let s = sx(b(12, 12, 8) | b(11, 10, 3) | b(6, 5, 6) | b(4, 3, 1) | b(2, 2, 5), 9) as u32;
        (s >> 12 & 1) << 31 | (s >> 5 & 63) << 25 | p1 << 15 | f3 << 12 | (s >> 1 & 15) << 8 | (s >> 11 & 1) << 7 | 0x63
    };
    let (w, d) = (b(12, 10, 3) | b(6, 6, 2) | b(5, 5, 6), b(12, 10, 3) | b(6, 5, 6));
    match (c & 3, c >> 13) {
        (0, 0) => {
            let n = b(12, 11, 4) | b(10, 7, 6) | b(6, 6, 2) | b(5, 5, 3);
            if n == 0 { 0 } else { tipo_i(n, 2, 0, p2, 0x13) }
        }
        (0, 2) => tipo_i(w, p1, 2, p2, 3),
        (0, 3) => tipo_i(d, p1, 3, p2, 3),
        (0, 6) => tipo_s(w, p2, p1, 2),
        (0, 7) => tipo_s(d, p2, p1, 3),
        (1, 0) => tipo_i(imm6, rd, 0, rd, 0x13),
        (1, 1) if rd != 0 => tipo_i(imm6, rd, 0, rd, 0x1b),
        (1, 2) => tipo_i(imm6, 0, 0, rd, 0x13),
        (1, 3) if rd == 2 => {
            let n = sx(b(12, 12, 9) | b(6, 6, 4) | b(5, 5, 6) | b(4, 3, 7) | b(2, 2, 5), 10) as u32;
            if n == 0 { 0 } else { tipo_i(n, 2, 0, 2, 0x13) }
        }
        (1, 3) if imm6 != 0 => imm6 << 12 | rd << 7 | 0x37,
        (1, 4) => match (b(11, 10, 0), b(12, 12, 0), b(6, 5, 0)) {
            (0, _, _) => tipo_i(imm6 & 63, p1, 5, p1, 0x13),
            (1, _, _) => tipo_i(imm6 & 63 | 0x400, p1, 5, p1, 0x13),
            (2, _, _) => tipo_i(imm6, p1, 7, p1, 0x13),
            (_, 0, 0) => tipo_r(0x20, p2, p1, 0, p1, 0x33),
            (_, 0, 1) => tipo_r(0, p2, p1, 4, p1, 0x33),
            (_, 0, 2) => tipo_r(0, p2, p1, 6, p1, 0x33),
            (_, 0, 3) => tipo_r(0, p2, p1, 7, p1, 0x33),
            (_, 1, 0) => tipo_r(0x20, p2, p1, 0, p1, 0x3b),
            (_, 1, 1) => tipo_r(0, p2, p1, 0, p1, 0x3b),
            _ => 0,
        },
        (1, 5) => salto(0),
        (1, 6) => rama(0),
        (1, 7) => rama(1),
        (2, 0) => tipo_i(imm6 & 63, rd, 1, rd, 0x13),
        (2, 2) if rd != 0 => tipo_i(b(12, 12, 5) | b(6, 4, 2) | b(3, 2, 6), 2, 2, rd, 3),
        (2, 3) if rd != 0 => tipo_i(b(12, 12, 5) | b(6, 5, 3) | b(4, 2, 6), 2, 3, rd, 3),
        (2, 4) => match (b(12, 12, 0), rd, rs2) {
            (0, 0, 0) => 0,
            (0, _, 0) => tipo_i(0, rd, 0, 0, 0x67),
            (0, _, _) => tipo_r(0, rs2, 0, 0, rd, 0x33),
            (_, 0, 0) => 0x0010_0073,
            (_, _, 0) => tipo_i(0, rd, 0, 1, 0x67),
            _ => tipo_r(0, rs2, rd, 0, rd, 0x33),
        },
        (2, 6) => tipo_s(b(12, 9, 2) | b(8, 7, 6), rs2, 2, 2),
        (2, 7) => tipo_s(b(12, 10, 3) | b(9, 7, 6), rs2, 2, 3),
        _ => 0,
    }
}

// Lo único que se ve desde fuera: dónde dejar las cosas, encender y correr. Una sola máquina y un solo hilo.

#[no_mangle]
pub extern "C" fn nucleo() -> *mut u8 {
    unsafe { MEM.as_mut_ptr().add(NUCLEO) }
}
#[no_mangle]
pub extern "C" fn dtb() -> *mut u8 {
    unsafe { MEM.as_mut_ptr().add(DTB) }
}
#[no_mangle]
pub extern "C" fn buzon() -> *mut u8 {
    unsafe { CORREO.as_mut_ptr() }
}
#[no_mangle]
pub extern "C" fn consola() -> *mut u8 {
    unsafe { CONSOLA.as_mut_ptr() }
}
#[no_mangle]
pub extern "C" fn consola_n() -> u32 {
    unsafe { M.consola as u32 }
}
#[no_mangle]
pub extern "C" fn hechas() -> u64 {
    unsafe { M.hechas }
}
#[no_mangle]
pub extern "C" fn encender() {
    unsafe {
        for c in 0..65536u32 {
            CORTAS[c as usize] = larga(c);
        }
        M.pc = BASE + NUCLEO as u64;
        M.x[11] = BASE + DTB as u64;
    }
}
#[no_mangle]
pub extern "C" fn correr(max: u64) -> u32 {
    unsafe { M.correr(&mut MEM, max) }
}
