# Contributing to NINT

Thank you for helping. NINT is open source (Apache 2.0) and anyone can propose a change.
*Versión en español más abajo.*

## How a change gets in

1. **Talk first (for big changes).** Open an issue describing the problem or idea. Small fixes (typos, a clear bug, a test) can go straight to step 2.
2. **Propose.** Fork the repository, create a branch, make your change and open a pull request against `main`. Fill in the pull request template.
3. **Review.** Changes are discussed in public on the pull request. A maintainer may ask for adjustments. Run the tests (below) before asking for review.
4. **Merge.** A maintainer merges the pull request once it is reviewed and the tests pass.
5. **Reaching the nodes.** Merging does not change any running node by itself:
   - **macOS and Linux nodes** only install code whose file list (`SHA256SUMS`) is signed with the NINT code-signing key (`nodo/nint_codigo_firmado.py`). A merged change reaches them when a maintainer publishes and signs a new release.
   - **Windows nodes** change only with a new version of the app in the Microsoft Store.
   - **Chain rules** (`cadena/`) change only when the validators upgrade.
   - The chain also records which app and engine versions the nodes approved by vote (`cadena/software_gov.go`), so anyone can check that what they downloaded is an approved version.

## Running the tests

See the "Running tests" section of the [README](README.md). In short:

```sh
cd cadena && GOTOOLCHAIN=go1.24.4 CGO_ENABLED=0 go test ./...
cd nodo && python3 -m unittest -v test_<name>      # needs: pip install cryptography
cd piloto && python3 -m unittest -v
```

Add or update a test for every behaviour you change. Tests must not need a live server, a GPU or a downloaded model: use the fakes already in the test files.

## What must never be committed

The repository is public. Never include:

- **Keys of any kind:** node keys, code-signing keys, wallet mnemonics, SSH keys, API tokens, passwords (`*.pem` and `*.key` are already ignored).
- **Real addresses:** server IPs, hostnames of private machines, alert or monitoring channel names. Scripts use the placeholder `SERVIDOR-NINT`.
- **Personal paths and data:** home folders (`/Users/<name>/…`), e-mail addresses, names of node operators, logs or databases from a real node.
- **Large files:** models, `*.msix`, `*.zip`, datasets. Link to them instead.

If you commit a secret by mistake, do not just delete it in a new commit: write to genesis@nint.ch so the key can be replaced.

## Style

- Most code comments and internal docs are in Spanish; English is welcome too. User-facing texts (apps, website) exist in English and Spanish: change both.
- Keep changes small and focused, one topic per pull request.
- Prefer simple, light solutions: nodes run in the background on ordinary 8 GB laptops.
- Do not weaken a safety rule (code signing, peer verification, penalties, the 21 % cap) without discussing it in an issue first.

## Security

Found a vulnerability? Write to genesis@nint.ch instead of opening a public issue.

## License

By contributing you agree that your contribution is licensed under the [Apache License 2.0](LICENSE), like the rest of the project.

---

# Cómo colaborar con NINT

Gracias por ayudar. NINT es código abierto (Apache 2.0) y cualquiera puede proponer un cambio.

## Cómo entra un cambio

1. **Hablarlo antes (si es grande).** Abre una «issue» con el problema o la idea. Los arreglos pequeños (una errata, un fallo claro, una prueba) pueden ir directos al paso 2.
2. **Proponer.** Haz una copia del repositorio («fork»), crea una rama, haz el cambio y abre una «pull request» contra `main`. Rellena la plantilla.
3. **Revisar.** El cambio se comenta en público. Quien mantiene el proyecto puede pedir ajustes. Pasa las pruebas (arriba) antes de pedir revisión.
4. **Unir.** Quien mantiene el proyecto une la pull request cuando está revisada y las pruebas pasan.
5. **Llegar a los nodos.** Unir no cambia por sí solo ningún nodo en marcha:
   - **Mac y Linux** solo instalan código cuya lista de huellas (`SHA256SUMS`) va firmada con la llave de código de NINT (`nodo/nint_codigo_firmado.py`). El cambio les llega cuando se publica y firma una versión nueva.
   - **Windows** cambia solo con una versión nueva de la app en la Microsoft Store.
   - **Las reglas de la cadena** (`cadena/`) cambian solo cuando los validadores se actualizan.
   - La cadena guarda además qué versiones de la app y del motor aprobaron los nodos con su voto (`cadena/software_gov.go`).

## Lo que nunca se sube

El repositorio es público. Nunca incluyas:

- **Llaves de ningún tipo:** de nodo, de firma de código, frases de monedero, llaves SSH, tokens, contraseñas.
- **Direcciones reales:** IPs de servidores, nombres de equipos privados, canales de alertas. Usa `SERVIDOR-NINT`.
- **Rutas y datos personales:** carpetas personales (`/Users/<nombre>/…`), correos, nombres de quienes tienen nodos, registros o bases de datos de un nodo real.
- **Ficheros grandes:** modelos, `*.msix`, `*.zip`, conjuntos de datos.

Si subes un secreto por error, no basta con borrarlo en otro commit: escribe a genesis@nint.ch para cambiar la llave.

## Estilo

- Cambios pequeños, un tema por pull request, con su prueba.
- Los textos que ve la gente (apps, web) están en inglés y español: cambia los dos.
- Soluciones sencillas y ligeras: los nodos trabajan en segundo plano en portátiles de 8 GB.
- No debilites una regla de seguridad (firma de código, revisión entre nodos, multas, tope del 21 %) sin hablarlo antes en una issue.

## Seguridad

¿Encontraste una vulnerabilidad? Escribe a genesis@nint.ch en vez de abrir una issue pública.

## Licencia

Al colaborar aceptas que tu aportación se publique con la [licencia Apache 2.0](LICENSE), como el resto del proyecto.
