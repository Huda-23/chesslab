"""Duelo: partida entre dos personas con código de invitación.

  GET  /duelo                       -> crear partida o unirse con un código
  POST /duelo/crear                 -> crea una partida y te da su código
  POST /duelo/unirse                -> entras en una partida con su código
  GET  /duelo/<codigo>              -> la partida (solo sus dos jugadores)
  POST /duelo/<codigo>/cancelar     -> borra una partida que nadie ha aceptado
  GET  /api/duelo/<codigo>          -> estado de la partida (el navegador lo pide cada segundo)
  POST /api/duelo/<codigo>/jugada   -> envías tu jugada
  POST /api/duelo/<codigo>/rendirse -> abandonas

Diferencia clave con /play: aquí hay DOS personas y cualquiera de ellas podría
hacer trampas editando las peticiones. Por eso el SERVIDOR es el árbitro:
  - guarda la partida (las jugadas) y la reconstruye con python-chess;
  - comprueba que la jugada es legal y que te toca a ti;
  - decide él cuándo y cómo acaba (mate, ahogado, tablas, abandono);
  - solo los dos jugadores pueden ver la partida o mover en ella.
El navegador solo dibuja lo que dice el servidor.
"""
import re
import secrets

import chess
import chess.pgn
from flask import (Blueprint, abort, current_app, flash, g, jsonify, redirect,
                   render_template, request, url_for)

from . import seguridad
from .auth import login_required
from .db import get_db
from .play import UCI_RE
from .routes import PORTADA_FEN, fen_a_tablero

bp = Blueprint("duelo", __name__)

# Códigos de 6 caracteres sin los que se confunden al dictarlos (0/O, 1/I/L).
# 31^6 ≈ 887 millones de combinaciones; además, probar códigos tiene límite.
ALFABETO = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODIGO_RE = re.compile(r"^[A-HJKMNP-Z2-9]{6}$")
MAX_JUGADAS = 600          # medias jugadas; una partida muy larga ronda las 200

MOTIVOS = {
    chess.Termination.CHECKMATE: "jaque mate",
    chess.Termination.STALEMATE: "rey ahogado",
    chess.Termination.INSUFFICIENT_MATERIAL: "material insuficiente",
    chess.Termination.SEVENTYFIVE_MOVES: "regla de las 75 jugadas",
    chess.Termination.FIVEFOLD_REPETITION: "quíntuple repetición",
}


# ---------- Ayudantes ----------

def nuevo_codigo():
    return "".join(secrets.choice(ALFABETO) for _ in range(6))


def buscar(codigo):
    """La partida con ese código, o None. El código se valida antes de consultar."""
    codigo = (codigo or "").strip().upper()
    if not CODIGO_RE.match(codigo):
        return None
    return get_db().execute(
        "SELECT d.*, w.username AS white_name, b.username AS black_name "
        "FROM duels d JOIN users w ON w.id = d.white_id "
        "LEFT JOIN users b ON b.id = d.black_id WHERE d.code = ?",
        (codigo,),
    ).fetchone()


def mi_color(duelo):
    """'w', 'b' o None si el usuario de la SESIÓN no juega esta partida."""
    if duelo["white_id"] == g.user["id"]:
        return "w"
    if duelo["black_id"] == g.user["id"]:
        return "b"
    return None


def duelo_propio(codigo):
    """La partida, solo si eres uno de sus jugadores. Si no: 404.

    404 y no 403: a quien no juega no le confirmamos ni que el código existe.
    """
    duelo = buscar(codigo)
    if duelo is None or mi_color(duelo) is None:
        abort(404)
    return duelo


def reconstruir(jugadas):
    """Tablero de python-chess a partir de las jugadas guardadas (UCI separadas por espacios)."""
    tablero = chess.Board()
    for uci in jugadas.split():
        tablero.push_uci(uci)
    return tablero


def estado_json(duelo):
    tablero = reconstruir(duelo["moves"])
    color = mi_color(duelo)
    return {
        "estado": duelo["status"],                       # esperando | jugando | terminada
        "jugadas": duelo["moves"].split(),
        "fen": tablero.fen(),
        "turno": "w" if tablero.turn == chess.WHITE else "b",
        "tu_color": color,
        "rival": duelo["black_name"] if color == "w" else duelo["white_name"],
        "resultado": duelo["result"],                    # 1-0 | 0-1 | 1/2-1/2
        "motivo": duelo["reason"],
    }


def guardar_en_historial(duelo, jugadas, resultado, motivo):
    """Al terminar, la partida va al historial (/perfil) de los dos jugadores."""
    tablero = reconstruir(jugadas)
    partida = chess.pgn.Game.from_board(tablero)
    partida.headers.update({
        "Event": "ChessLab · duelo", "Site": "ChessLab",
        "White": duelo["white_name"], "Black": duelo["black_name"] or "?",
        "Result": resultado, "Termination": motivo,
    })
    pgn = str(partida)
    para_blancas = {"1-0": "victoria", "0-1": "derrota"}.get(resultado, "tablas")
    para_negras = {"1-0": "derrota", "0-1": "victoria"}.get(resultado, "tablas")
    get_db().executemany(
        "INSERT INTO games (user_id, result, pgn) VALUES (?, ?, ?)",
        [(duelo["white_id"], para_blancas, pgn), (duelo["black_id"], para_negras, pgn)],
    )


def terminar(duelo, jugadas, resultado, motivo):
    """Cierra la partida SOLO si nadie la ha cambiado entretanto (ver jugada())."""
    db = get_db()
    cambio = db.execute(
        "UPDATE duels SET moves = ?, status = 'terminada', result = ?, reason = ?, "
        "updated_at = CURRENT_TIMESTAMP WHERE id = ? AND status = 'jugando' AND moves = ?",
        (jugadas, resultado, motivo, duelo["id"], duelo["moves"]),
    ).rowcount
    if cambio:
        guardar_en_historial(duelo, jugadas, resultado, motivo)
        current_app.logger.info("DUELO terminado: codigo=%s resultado=%s motivo=%s",
                                duelo["code"], resultado, motivo)
    db.commit()
    return bool(cambio)


# ---------- Páginas ----------

@bp.get("/duelo")
@login_required
def lobby():
    # Solo tus partidas (filtro por el usuario de la SESIÓN)
    mias = get_db().execute(
        "SELECT d.code, d.status, d.moves, d.white_id, w.username AS white_name, "
        "b.username AS black_name FROM duels d JOIN users w ON w.id = d.white_id "
        "LEFT JOIN users b ON b.id = d.black_id "
        "WHERE (d.white_id = ? OR d.black_id = ?) AND d.status != 'terminada' "
        "ORDER BY d.updated_at DESC LIMIT 10",
        (g.user["id"], g.user["id"]),
    ).fetchall()
    return render_template("duelo_lobby.html", mias=mias)


@bp.post("/duelo/crear")
@login_required
def crear():
    db = get_db()
    # Una sola partida "esperando" por persona: si ya tienes una, te lleva a ella
    pendiente = db.execute(
        "SELECT code FROM duels WHERE status = 'esperando' AND (white_id = ? OR black_id = ?)",
        (g.user["id"], g.user["id"]),
    ).fetchone()
    if pendiente:
        return redirect(url_for("duelo.partida", codigo=pendiente["code"]))

    # El color se sortea. La columna white_id es obligatoria, así que si te tocan
    # negras la partida empieza con white_id = tú y se recoloca al unirse el rival.
    blancas = secrets.choice((True, False))
    while True:
        codigo = nuevo_codigo()
        if not db.execute("SELECT 1 FROM duels WHERE code = ?", (codigo,)).fetchone():
            break
    db.execute(
        "INSERT INTO duels (code, white_id, black_id, creator_white) VALUES (?, ?, NULL, ?)",
        (codigo, g.user["id"], 1 if blancas else 0),
    )
    db.commit()
    current_app.logger.info("DUELO creado: codigo=%s usuario=%s", codigo, g.user["username"])
    return redirect(url_for("duelo.partida", codigo=codigo))


@bp.post("/duelo/unirse")
@login_required
def unirse():
    clave = g.user["id"]
    espera = seguridad.DUELO_UNIRSE.espera(clave)
    if espera:
        current_app.logger.warning("DUELO unirse bloqueado por límite: usuario=%s", g.user["username"])
        flash(f"Demasiados códigos probados. Espera {espera // 60 + 1} min.", "error")
        return redirect(url_for("duelo.lobby")), 303

    codigo = request.form.get("codigo", "").strip().upper()
    duelo = buscar(codigo)
    if duelo is not None and mi_color(duelo) is not None:
        return redirect(url_for("duelo.partida", codigo=duelo["code"]))   # ya juegas en ella

    unido = False
    if duelo is not None and duelo["status"] == "esperando":
        # Si el creador quería blancas, tú eres negras; si no, se recolocan las columnas.
        if duelo["creator_white"]:
            sql = ("UPDATE duels SET black_id = ?, status = 'jugando', updated_at = CURRENT_TIMESTAMP "
                   "WHERE id = ? AND status = 'esperando'")
        else:
            sql = ("UPDATE duels SET black_id = white_id, white_id = ?, status = 'jugando', "
                   "updated_at = CURRENT_TIMESTAMP WHERE id = ? AND status = 'esperando'")
        # "AND status = 'esperando'": si dos personas se unen a la vez, solo entra una
        unido = get_db().execute(sql, (g.user["id"], duelo["id"])).rowcount == 1
        get_db().commit()

    if not unido:
        # Mismo mensaje para "no existe" y "ya empezada": no damos pistas a quien prueba códigos
        seguridad.DUELO_UNIRSE.registrar(clave)
        current_app.logger.warning("DUELO código no válido: usuario=%s ip=%s",
                                   g.user["username"], request.remote_addr)
        flash("Ese código no corresponde a ninguna partida libre.", "error")
        return redirect(url_for("duelo.lobby")), 303

    current_app.logger.info("DUELO unido: codigo=%s usuario=%s", duelo["code"], g.user["username"])
    return redirect(url_for("duelo.partida", codigo=duelo["code"]))


@bp.get("/duelo/<codigo>")
@login_required
def partida(codigo):
    duelo = buscar(codigo)
    if duelo is None:
        abort(404)
    color = mi_color(duelo)
    if color is None:
        # Llegas con el enlace de invitación: te ofrecemos unirte (si sigue libre)
        if duelo["status"] != "esperando":
            abort(404)
        return render_template("duelo_unirse.html", codigo=duelo["code"],
                               anfitrion=duelo["white_name"])

    # Mientras se espera rival, el creador ve su color sorteado
    if duelo["status"] == "esperando":
        color = "w" if duelo["creator_white"] else "b"
    filas = fen_a_tablero(PORTADA_FEN)
    if color == "b":   # juegas con negras: tablero girado (tus piezas abajo)
        filas = [list(reversed(fila)) for fila in reversed(filas)]
    return render_template("duelo.html", duelo=duelo, color=color, tablero=filas)


@bp.post("/duelo/<codigo>/cancelar")
@login_required
def cancelar(codigo):
    duelo = duelo_propio(codigo)
    db = get_db()
    db.execute("DELETE FROM duels WHERE id = ? AND status = 'esperando'", (duelo["id"],))
    db.commit()
    return redirect(url_for("duelo.lobby"))


# ---------- API que usa duelo.js ----------

@bp.get("/api/duelo/<codigo>")
@login_required
def estado(codigo):
    espera = seguridad.DUELO_ESTADO.espera(g.user["id"])
    if espera:
        return seguridad.respuesta_429(espera)
    seguridad.DUELO_ESTADO.registrar(g.user["id"])
    duelo = duelo_propio(codigo)
    datos = estado_json(duelo)
    if duelo["status"] == "esperando":   # aún no hay columnas definitivas
        datos["tu_color"] = "w" if duelo["creator_white"] else "b"
        datos["rival"] = None
    return jsonify(datos)


@bp.post("/api/duelo/<codigo>/jugada")
@login_required
def jugada(codigo):
    espera = seguridad.DUELO_JUGADA.espera(g.user["id"])
    if espera:
        return seguridad.respuesta_429(espera)
    seguridad.DUELO_JUGADA.registrar(g.user["id"])

    duelo = duelo_propio(codigo)
    uci = request.form.get("uci", "")
    if duelo["status"] != "jugando":
        return jsonify(error="La partida no está en juego."), 409

    # "version" = cuántas jugadas veía tu navegador. Si no coincide, tu tablero
    # está desfasado (o te has adelantado): se rechaza y el navegador se resincroniza.
    if request.form.get("version") != str(len(duelo["moves"].split())):
        return jsonify(error="La partida ha cambiado. Actualizando..."), 409

    tablero = reconstruir(duelo["moves"])
    color = mi_color(duelo)
    if (tablero.turn == chess.WHITE) != (color == "w"):
        return jsonify(error="No es tu turno."), 409

    # Formato y legalidad: lo decide python-chess, no el navegador
    if not UCI_RE.match(uci):
        abort(400)
    movimiento = chess.Move.from_uci(uci)
    if movimiento not in tablero.legal_moves:
        current_app.logger.warning("DUELO jugada ilegal rechazada: codigo=%s usuario=%s uci=%s",
                                   duelo["code"], g.user["username"], uci)
        return jsonify(error="Jugada ilegal."), 400

    tablero.push(movimiento)
    jugadas = (duelo["moves"] + " " + uci).strip()
    final = tablero.outcome()   # mate, ahogado, material insuficiente, 75 jugadas, 5 repeticiones
    if final is None and len(tablero.move_stack) >= MAX_JUGADAS:
        final_resultado, final_motivo = "1/2-1/2", "límite de jugadas"
    elif final is not None:
        final_resultado, final_motivo = final.result(), MOTIVOS.get(final.termination, "fin")
    else:
        final_resultado = None

    if final_resultado:
        ok = terminar(duelo, jugadas, final_resultado, final_motivo)
    else:
        db = get_db()
        # "AND moves = ?": si llegan dos peticiones a la vez, solo vale la primera
        ok = db.execute(
            "UPDATE duels SET moves = ?, updated_at = CURRENT_TIMESTAMP "
            "WHERE id = ? AND status = 'jugando' AND moves = ?",
            (jugadas, duelo["id"], duelo["moves"]),
        ).rowcount == 1
        db.commit()
    if not ok:
        return jsonify(error="La partida ha cambiado. Actualizando..."), 409
    return jsonify(estado_json(buscar(codigo)))


@bp.post("/api/duelo/<codigo>/rendirse")
@login_required
def rendirse(codigo):
    duelo = duelo_propio(codigo)
    if duelo["status"] != "jugando":
        return jsonify(error="La partida no está en juego."), 409
    resultado = "0-1" if mi_color(duelo) == "w" else "1-0"
    terminar(duelo, duelo["moves"], resultado, "abandono")
    return jsonify(estado_json(buscar(codigo)))
