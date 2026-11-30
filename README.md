# ChessLab

Web de ajedrez para la práctica **CiberFaro LAB · Puesta en Producción Segura**.
Hecha con Flask, SQLite y Docker, y pensada para ejecutarse **solo en local**
(`127.0.0.1`).

## Qué tiene

| Página | Qué hace | ¿Sesión? |
|---|---|---|
| `/` | Portada con partida animada y estadísticas globales | No |
| `/registro`, `/login` | Alta y acceso de usuarios | No |
| `/play` | Partida contra el bot (Stockfish local): arrastrar o clic, flechas con clic derecho, revisión de jugadas y juego completo con teclado | Sí |
| `/duelo` | Partida contra otra persona con código de invitación; el servidor hace de árbitro | Sí |
| `/learn` | Academia: piezas, reglas, aperturas, problemas y opiniones | Ver: no · Opinar: sí |
| `/premium` | Planes y pago **simulado** de ChessLab PRO | Ver: no · Pagar: sí |
| `/perfil` | Estadísticas e historial de partidas propio | Sí |
| `/health` | Comprobación de estado para el healthcheck de Docker | No |

## Requisitos

- Docker con Docker Compose (en Windows, Docker Desktop **abierto**).
- Git.

## Arranque

```bash
git clone https://github.com/Huda-23/chesslab.git
cd chesslab
cp .env.example .env          # en PowerShell: Copy-Item .env.example .env
```

Edita `.env` y cambia `SESSION_SECRET` por un valor largo y aleatorio. Puedes
generar uno con:

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

Después:

```bash
docker compose up --build -d
docker compose ps             # el estado debe acabar en "(healthy)"
docker compose logs web --tail 20
```

En los logs debe aparecer `Stockfish listo: /usr/games/stockfish`.
Abre <http://localhost:8000>.

> **Primer build lento:** instalar Stockfish descarga unos 60 MB de los
> repositorios de Debian. En una red lenta puede tardar varios minutos sin
> mostrar progreso. Para verlo: `docker compose --progress=plain build`.
> Los siguientes builds reutilizan esa capa y tardan segundos.

## Variables de entorno (`.env`)

| Variable | Obligatoria | Para qué sirve |
|---|---|---|
| `SESSION_SECRET` | Sí | Firma las cookies de sesión. Si falta o vale `cambia-esto`, la app **no arranca**. |
| `DATABASE_PATH` | No | Ruta de la base SQLite dentro del contenedor (por defecto `/data/chesslab.db`, en el volumen). |
| `COOKIE_SECURE` | No | `1` solo si se sirve por HTTPS: la cookie de sesión no viajará por HTTP. En localhost, sin poner. |
| `STOCKFISH_PATH` | No | Ruta del motor (por defecto `/usr/games/stockfish`). |
| `LAN_IP` | No | IP de tu ordenador en la red local. Solo la usa `compose.lan.yaml` (duelos en clase). |

`.env` **nunca** se sube al repositorio (está en `.gitignore` y `.dockerignore`).

## Comandos útiles

```bash
docker compose logs -f web        # ver los logs en directo (Ctrl+C para salir)
docker compose down               # parar (los datos se conservan en el volumen)
docker compose down -v            # parar y BORRAR la base de datos
```

## Jugar un duelo en la red local

Por defecto ChessLab solo escucha en `127.0.0.1`: nadie más puede entrar. Para
jugar con alguien de clase hay que abrirlo **solo mientras jugáis**:

1. Averigua tu IP en la red de clase: `hostname -I` (la primera, tipo `192.168.x.x` o `10.x.x.x`).
2. Añádela a `.env`: `LAN_IP=192.168.1.50`.
3. Arranca con el archivo extra:
   ```bash
   docker compose -f compose.yaml -f compose.lan.yaml up -d
   ss -tlnp | grep 8000      # debe escuchar en 127.0.0.1:8000 y en TU_IP:8000
   ```
4. Deja entrar **solo** a tu rival (cambia la IP por la de su ordenador):
   ```bash
   sudo iptables -I DOCKER-USER -p tcp --dport 8000 ! -s IP_DEL_RIVAL -j DROP
   sudo iptables -L DOCKER-USER -n --line-numbers     # comprobar la regla
   ```
5. Tu rival abre `http://TU_IP:8000`, se registra y escribe el código del duelo.

Al terminar, cierra:

```bash
sudo iptables -D DOCKER-USER -p tcp --dport 8000 ! -s IP_DEL_RIVAL -j DROP
docker compose up -d       # vuelve a solo 127.0.0.1
```

> **Docker se salta `ufw`.** Un puerto publicado por Docker queda abierto
> aunque `ufw` diga que no: Docker mete sus reglas en iptables antes que las
> de `ufw`. Por eso el filtro va en la cadena `DOCKER-USER`, que Docker
> reserva para las reglas del administrador y consulta antes que las suyas.
> Las reglas de iptables desaparecen al reiniciar.

> **En la red viaja todo sin cifrar (HTTP).** Cualquiera que esnife la red de
> clase podría ver contraseñas y cookies. Para los duelos, usad cuentas con
> contraseñas de usar y tirar.

## Tests

Los tests usan un bot de mentira y una base de datos temporal, así que no
necesitan Docker ni Stockfish.

```bash
python -m venv .venv
source .venv/bin/activate         # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements.txt -r requirements-dev.txt
PYTHONPATH=. pytest -q            # Windows: $env:PYTHONPATH="."; pytest -q
```

Cubren CSRF, aislamiento entre usuarios, ventajas PRO decididas en el servidor,
inyección en el motor, redirección abierta, inyección SQL, XSS, cabeceras de
seguridad y límites de peticiones.

## Estructura

```
app/
  __init__.py      crea la app, lee .env y registra las partes
  seguridad.py     cabeceras (CSP...), tope de tamaño y limitador de peticiones
  auth.py          registro, login, CSRF, perfil
  play.py          /play y sus API (jugada del bot, guardar partida)
  duelo.py         duelos entre dos personas (python-chess hace de árbitro)
  motor.py         conversación con Stockfish (UCI) con límites de tiempo y salida
  learn.py         academia /learn y opiniones
  premium.py       planes y pago simulado
  routes.py        portada y /health
  db.py            conexión y esquema SQLite
  templates/       HTML (Jinja, autoescapado)
  static/          CSS, JS propio y chess.js (vendor)
tests/             pytest
compose.lan.yaml   solo para duelos en la red local (ver arriba)
```

## Medidas de seguridad

- **Secretos fuera del código:** `SESSION_SECRET` llega por `.env`; sin él la app no arranca.
- **Contenedor:** usuario sin privilegios (`appuser`), puerto publicado solo en `127.0.0.1`, datos en un volumen y healthcheck.
- **Contraseñas:** guardadas con hash (Werkzeug), nunca en claro.
- **Inyección SQL:** todas las consultas son parametrizadas.
- **XSS:** autoescapado de Jinja, ningún `innerHTML` en el JavaScript y **CSP estricta** (`script-src 'self'; style-src 'self'`, sin `unsafe-inline`).
- **CSRF:** token por sesión en todos los POST; cookies `HttpOnly` y `SameSite=Lax`.
- **Control de acceso:** cada consulta usa el usuario de la sesión, nunca un id enviado por el cliente. Las ventajas PRO se deciden en el servidor.
- **Duelos:** el servidor guarda la partida y comprueba con python-chess cada jugada (legalidad, turno y que nadie se adelante). Solo los dos jugadores pueden ver o mover; a los demás se les responde 404. Los códigos de invitación tienen límite de intentos.
- **Fuerza bruta y abuso:** límite de intentos de login (por IP y por usuario), de registros y de jugadas pedidas al bot.
- **Motor:** el FEN se valida antes de llegar a Stockfish (sin saltos de línea: no se pueden colar órdenes), con tiempo y salida limitados y el proceso siempre cerrado.
- **Pago simulado:** los datos de la tarjeta no salen del navegador (los campos no tienen `name`).
- **Sin terceros en el navegador:** todo se sirve desde `/static`; chess.js está copiado en el repositorio y verificado por hash.
- **Logs:** se registran los logins, los registros, los fallos de CSRF y los bloqueos por límite, sin contraseñas.

## Limitaciones conocidas

- El limitador de peticiones vive en memoria: cada worker de gunicorn lleva su cuenta y se reinicia con el contenedor. En producción se usaría un almacén compartido (por ejemplo, Redis).
- El resultado de la partida lo comunica el navegador. Falsearlo solo cambia las estadísticas propias.
- Los duelos no tienen reloj: una partida abandonada sin rendirse se queda abierta.
- No hay HTTPS: es un laboratorio local. Con HTTPS habría que activar `COOKIE_SECURE=1` y HSTS.

## Licencias de terceros

- [chess.js](https://github.com/jhlywa/chess.js): licencia BSD-2-Clause (ver `app/static/vendor/chessjs/LICENSE`).
- [python-chess](https://github.com/niklasf/python-chess): GPLv3, instalado con pip al construir la imagen.
- [Stockfish](https://stockfishchess.org/): GPLv3, instalado desde los repositorios oficiales de Debian al construir la imagen.
