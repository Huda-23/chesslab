"""Duelos entre dos personas: el servidor es el árbitro."""
import re

import pytest

from conftest import TOKEN, crear_y_entrar, post


def crear_duelo(app):
    """ana crea un duelo y beto se une. Devuelve (código, cliente blancas, cliente negras)."""
    ana = crear_y_entrar(app, "ana")
    beto = crear_y_entrar(app, "beto")
    resp = post(ana, "/duelo/crear")
    codigo = resp.headers["Location"].rsplit("/", 1)[1]
    post(beto, "/duelo/unirse", codigo=codigo)
    color_ana = ana.get(f"/api/duelo/{codigo}").get_json()["tu_color"]
    return (codigo, ana, beto) if color_ana == "w" else (codigo, beto, ana)


def mover(cliente, codigo, uci):
    estado = cliente.get(f"/api/duelo/{codigo}").get_json()
    return post(cliente, f"/api/duelo/{codigo}/jugada", uci=uci, version=str(len(estado["jugadas"])))


def test_crear_da_un_codigo_valido_y_colores_opuestos(app):
    codigo, blancas, negras = crear_duelo(app)
    assert re.fullmatch(r"[A-HJKMNP-Z2-9]{6}", codigo)
    eb = blancas.get(f"/api/duelo/{codigo}").get_json()
    en = negras.get(f"/api/duelo/{codigo}").get_json()
    assert eb["estado"] == en["estado"] == "jugando"
    assert (eb["tu_color"], en["tu_color"]) == ("w", "b")
    assert eb["rival"] and en["rival"] and eb["rival"] != en["rival"]


def test_partida_completa_mate_del_pastor_y_queda_en_historial(app):
    codigo, blancas, negras = crear_duelo(app)
    for jugador, uci in [(blancas, "e2e4"), (negras, "e7e5"), (blancas, "f1c4"), (negras, "b8c6"),
                         (blancas, "d1h5"), (negras, "g8f6")]:
        assert mover(jugador, codigo, uci).status_code == 200
    final = mover(blancas, codigo, "h5f7").get_json()
    assert (final["estado"], final["resultado"], final["motivo"]) == ("terminada", "1-0", "jaque mate")
    assert "victoria" in blancas.get("/perfil").get_data(as_text=True).lower()
    perfil_negras = negras.get("/perfil").get_data(as_text=True)
    assert "ChessLab · duelo" in perfil_negras and "Qxf7#" in perfil_negras
    # Terminada: ya no se puede mover
    assert mover(negras, codigo, "e8e7").status_code == 409


def test_jugada_ilegal_rechazada_por_el_servidor(app):
    codigo, blancas, _ = crear_duelo(app)
    assert mover(blancas, codigo, "e2e5").status_code == 400      # peón 3 casillas
    assert mover(blancas, codigo, "e1e2").status_code == 400      # rey sobre su peón
    assert blancas.get(f"/api/duelo/{codigo}").get_json()["jugadas"] == []


@pytest.mark.parametrize("uci", ["", "e2e4\nquit", "e2-e4", "z9z9", "e2e4' OR 1=1--", "e7e8k"])
def test_formato_raro_rechazado(app, uci):
    codigo, blancas, _ = crear_duelo(app)
    assert mover(blancas, codigo, uci).status_code == 400


def test_no_puedes_mover_en_el_turno_del_rival(app):
    codigo, blancas, negras = crear_duelo(app)
    assert mover(negras, codigo, "e7e5").status_code == 409       # empiezan blancas
    assert mover(blancas, codigo, "e2e4").status_code == 200
    assert mover(blancas, codigo, "d2d4").status_code == 409      # otra vez blancas: no


def test_version_desfasada_no_duplica_jugadas(app):
    codigo, blancas, _ = crear_duelo(app)
    assert post(blancas, f"/api/duelo/{codigo}/jugada", uci="e2e4", version="0").status_code == 200
    # Misma petición repetida (doble clic, reenvío): se rechaza
    assert post(blancas, f"/api/duelo/{codigo}/jugada", uci="e2e4", version="0").status_code == 409


def test_un_tercero_no_puede_ver_ni_mover(app):
    codigo, _, _ = crear_duelo(app)
    carla = crear_y_entrar(app, "carla")
    assert carla.get(f"/duelo/{codigo}").status_code == 404
    assert carla.get(f"/api/duelo/{codigo}").status_code == 404
    assert post(carla, f"/api/duelo/{codigo}/jugada", uci="e2e4", version="0").status_code == 404
    assert post(carla, f"/api/duelo/{codigo}/rendirse").status_code == 404
    # Ni unirse: la partida ya tiene dos jugadores
    post(carla, "/duelo/unirse", codigo=codigo)
    assert carla.get(f"/api/duelo/{codigo}").status_code == 404


def test_rendirse(app):
    codigo, blancas, negras = crear_duelo(app)
    fin = post(negras, f"/api/duelo/{codigo}/rendirse").get_json()
    assert (fin["resultado"], fin["motivo"]) == ("1-0", "abandono")


def test_no_te_puedes_unir_a_tu_propia_partida(app):
    ana = crear_y_entrar(app, "ana")
    codigo = post(ana, "/duelo/crear").headers["Location"].rsplit("/", 1)[1]
    post(ana, "/duelo/unirse", codigo=codigo)
    assert ana.get(f"/api/duelo/{codigo}").get_json()["estado"] == "esperando"


def test_enlace_de_invitacion_no_une_por_get(app):
    ana = crear_y_entrar(app, "ana")
    beto = crear_y_entrar(app, "beto")
    codigo = post(ana, "/duelo/crear").headers["Location"].rsplit("/", 1)[1]
    html = beto.get(f"/duelo/{codigo}").get_data(as_text=True)
    assert "Aceptar el reto" in html
    assert ana.get(f"/api/duelo/{codigo}").get_json()["estado"] == "esperando"   # sigue libre


def test_probar_codigos_tiene_limite(app):
    beto = crear_y_entrar(app, "beto")
    for i in range(10):
        post(beto, "/duelo/unirse", codigo=f"AAAA{i + 2}A")
    resp = post(beto, "/duelo/unirse", codigo="ZZZZZZ")
    assert resp.status_code == 303
    assert "Demasiados" in beto.get("/duelo").get_data(as_text=True)


def test_duelo_exige_sesion_y_csrf(app, cliente):
    assert cliente.get("/duelo").status_code == 302
    ana = crear_y_entrar(app, "ana")
    assert ana.post("/duelo/crear", data={}).status_code == 400
    assert ana.post("/duelo/crear", data={"csrf_token": TOKEN + "x"}).status_code == 400
