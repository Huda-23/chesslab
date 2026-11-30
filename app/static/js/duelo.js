/* ==========================================================================
   ChessLab · duelo entre dos personas (/duelo/<codigo>)

   El SERVIDOR es el árbitro: guarda la partida y comprueba cada jugada con
   python-chess. Este archivo solo:
     1. pregunta al servidor el estado de la partida cada segundo ("polling"),
     2. dibuja en el tablero lo que el servidor dice,
     3. cuando te toca, te deja mover y envía tu jugada (con el token CSRF).
   Si el servidor rechaza una jugada (ilegal, no era tu turno...), el tablero
   vuelve a la posición que dice el servidor.

   Igual que el resto de la web: nada de innerHTML ni style="...".
   ========================================================================== */

import { Chess } from "../vendor/chessjs/chess.js";
import { TableroInteractivo } from "./tablero.js";

const INICIAL = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1";
const CADA_MS = 1000;          // cada cuánto se pregunta al servidor

const raiz = document.querySelector("[data-duelo]");
const $ = (sel) => raiz.querySelector(sel);
const MI_COLOR = raiz.dataset.color;            // "w" o "b"
const CSRF = raiz.dataset.csrf;
const URL_ESTADO = raiz.dataset.urlEstado;
const URL_JUGADA = raiz.dataset.urlJugada;
const URL_RENDIRSE = raiz.dataset.urlRendirse;

const textoEstado = $("[data-estado-texto]");
const caja = $("[data-estado]");
const lista = $("[data-jugadas]");
const listaVacia = $("[data-jugadas-vacio]");
const anuncio = $("[data-anuncio]");
const panelEspera = $("[data-espera]");
const panelFinal = $("[data-resultado]");
const botonRendirse = $('[data-accion="rendirse"]');

let aplicadas = [];            // jugadas (UCI) que ya están en el tablero
let estado = null;             // última respuesta del servidor
let ocupado = false;           // animando o enviando: no sincronizar a la vez
let enviando = false;          // tu jugada va de camino al servidor
let finMostrado = false;
let temporizador = null;

// Revisión de jugadas (como en /play): "vista" = cuántas jugadas se ven en el tablero.
// Si vista === aplicadas.length estás en la posición actual; si no, mirando el pasado.
let posiciones = [INICIAL];    // FEN tras cada jugada (posiciones[0] = inicial)
let detalle = [];              // cada jugada con from/to/san/flags (para animar y describir)
let vista = 0;
const enVivo = () => vista === aplicadas.length;

const tablero = new TableroInteractivo($(".board"), { fen: INICIAL, alMover: enviarJugada });

// Notación en español: N->C (caballo), B->A (alfil), R->T (torre), Q->D (dama), K->R (rey)
const LETRAS_ES = { N: "C", B: "A", R: "T", Q: "D", K: "R" };
const traducir = (san) => san.replace(/[NBRQK]/g, (l) => LETRAS_ES[l]);

function ponerEstado(texto, clase = "") {
  textoEstado.textContent = texto;
  caja.className = "status" + (clase ? " " + clase : "");
}

/* ---------- Comunicación con el servidor ---------- */

async function pedirEstado() {
  const r = await fetch(URL_ESTADO, { headers: { Accept: "application/json" } });
  if (r.status === 429) throw new Error("limite");
  if (!r.ok) throw new Error("http " + r.status);
  return r.json();
}

async function enviar(url, campos) {
  const datos = new URLSearchParams({ csrf_token: CSRF, ...campos });
  const r = await fetch(url, { method: "POST", body: datos });
  let json = null;
  try { json = await r.json(); } catch { /* respuesta sin JSON (p. ej. 400) */ }
  return { ok: r.ok, status: r.status, json };
}

/* ---------- Dibujar lo que dice el servidor ---------- */

function marcarUltima(uci) {
  tablero.quitar("sq--last");
  if (!uci) return;
  tablero.casilla(uci.slice(0, 2)).classList.add("sq--last");
  tablero.casilla(uci.slice(2, 4)).classList.add("sq--last");
}

// Lista de jugadas en notación española (se recalcula desde las jugadas UCI).
// Cada jugada es un BOTÓN: con ratón o teclado (Tab + Intro) llevas el tablero a ella.
function pintarLista(jugadas) {
  const partida = new Chess();
  lista.replaceChildren();
  posiciones = [INICIAL];
  detalle = [];
  jugadas.forEach((uci, i) => {
    const j = partida.move({ from: uci.slice(0, 2), to: uci.slice(2, 4), promotion: uci[4] });
    posiciones.push(partida.fen());
    detalle.push(j);
    if (i % 2 === 0) {
      const fila = document.createElement("li");
      const numero = document.createElement("span");
      numero.className = "move-num";
      numero.textContent = i / 2 + 1 + ".";
      fila.append(numero);
      lista.append(fila);
    }
    const texto = document.createElement("button");
    texto.type = "button";
    texto.className = "move";
    texto.dataset.ply = i + 1;
    texto.textContent = traducir(j.san);
    lista.lastElementChild.append(texto);
  });
  listaVacia.hidden = jugadas.length > 0;
  return partida;
}

async function sincronizar(datos) {
  estado = datos;
  const nuevas = datos.jugadas;
  const mismoInicio = aplicadas.every((uci, i) => nuevas[i] === uci);
  const hayNovedad = nuevas.length !== aplicadas.length || !mismoInicio;

  // Estabas mirando una jugada antigua y llega una nueva: vuelves a la partida para verla
  if (hayNovedad && !enVivo()) {
    tablero.cargar(posiciones[aplicadas.length] || INICIAL);
    marcarUltima(aplicadas[aplicadas.length - 1]);
    vista = aplicadas.length;
  }

  if (mismoInicio && nuevas.length === aplicadas.length + 1) {
    // Lo normal: el rival ha hecho UNA jugada -> se anima
    const uci = nuevas[nuevas.length - 1];
    const j = await tablero.jugar({ from: uci.slice(0, 2), to: uci.slice(2, 4), promotion: uci[4] });
    if (j) {
      aplicadas = nuevas.slice();
      anuncio.textContent = (j.color === MI_COLOR ? "Juegas " : "Tu rival juega ") + traducir(j.san);
    }
  }
  if (!(aplicadas.length === nuevas.length && aplicadas.every((uci, i) => nuevas[i] === uci))) {
    // Cualquier otro caso (al cargar, tras un rechazo...): se coloca la posición del servidor
    tablero.cargar(datos.fen);
    marcarUltima(nuevas[nuevas.length - 1]);
    tablero.marcarJaque();
    aplicadas = nuevas.slice();
  }

  if (hayNovedad || lista.querySelectorAll(".move").length !== nuevas.length) {
    pintarLista(nuevas);
    vista = aplicadas.length;
  }
  actualizarNavegacion();

  // Nombres y paneles
  $("[data-rival]").textContent = datos.rival || "Esperando rival…";
  panelEspera.hidden = datos.estado !== "esperando";

  const miTurno = datos.estado === "jugando" && datos.turno === MI_COLOR;
  // Solo se desactiva cuando de verdad deja de ser tu turno (o mientras se envía tu jugada)
  if (!enviando) tablero.activar(miTurno && enVivo());
  botonRendirse.disabled = datos.estado !== "jugando";

  if (datos.estado === "esperando") {
    ponerEstado("Esperando a que tu rival se una…", "is-thinking");
  } else if (datos.estado === "jugando") {
    const jaque = tablero.juego.inCheck() ? " ¡Jaque!" : "";
    if (miTurno) ponerEstado("Te toca mover." + jaque, jaque ? "is-check" : "");
    else ponerEstado("Turno de " + datos.rival + "…" + jaque, jaque ? "is-check" : "is-thinking");
  } else {
    mostrarFinal(datos);
  }
}

function mostrarFinal(datos) {
  tablero.activar(false);
  ponerEstado("Partida terminada.", "is-over");
  if (finMostrado) return;
  finMostrado = true;
  const ganador = datos.resultado === "1-0" ? "w" : datos.resultado === "0-1" ? "b" : null;
  let icono, titulo;
  if (!ganador) { icono = "½"; titulo = "Tablas"; }
  else if (ganador === MI_COLOR) { icono = "♚︎"; titulo = "¡Has ganado!"; }
  else { icono = "♟︎"; titulo = "Has perdido"; }
  let motivo = "Por " + datos.motivo + ".";
  if (datos.motivo === "abandono") motivo = ganador === MI_COLOR ? "Tu rival ha abandonado." : "Has abandonado.";
  $("[data-resultado-icono]").textContent = icono;
  $("[data-resultado-titulo]").textContent = titulo;
  $("[data-resultado-motivo]").textContent = motivo;
  panelFinal.hidden = false;
  anuncio.textContent = titulo + ". " + motivo;
}

/* ---------- Revisar jugadas: botones, teclado, lista y clic en el tablero ---------- */

const botonesNav = {
  inicio: $('[data-ir="inicio"]'), anterior: $('[data-ir="anterior"]'),
  siguiente: $('[data-ir="siguiente"]'), final: $('[data-ir="final"]'),
};
const marco = raiz.querySelector(".board-frame");
const avisoRevision = $("[data-revision]");
const textoRevision = $("[data-revision-texto]");
const reducirMovimiento = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

function describir(n) {
  if (n === 0) return "la posición inicial";
  const j = detalle[n - 1];
  return Math.ceil(n / 2) + (j.color === "w" ? ". " : "... ") + traducir(j.san);
}

function actualizarNavegacion() {
  const total = aplicadas.length;
  botonesNav.inicio.disabled = botonesNav.anterior.disabled = vista === 0;
  botonesNav.siguiente.disabled = botonesNav.final.disabled = enVivo();
  marco.classList.toggle("is-reviewing", !enVivo());
  avisoRevision.hidden = enVivo();
  textoRevision.textContent = "Viendo " + describir(vista) + " (" + vista + " de " + total + ")";

  lista.querySelectorAll(".is-current").forEach((el) => {
    el.classList.remove("is-current");
    el.removeAttribute("aria-current");
  });
  const actual = lista.querySelector('[data-ply="' + vista + '"]');
  if (actual) {
    actual.classList.add("is-current");
    actual.setAttribute("aria-current", "step");
    // Desplaza solo la lista (no la página) para que se vea la jugada
    const fila = actual.closest("li");
    if (fila.offsetTop < lista.scrollTop) lista.scrollTop = fila.offsetTop;
    else if (fila.offsetTop + fila.offsetHeight > lista.scrollTop + lista.clientHeight) {
      lista.scrollTop = fila.offsetTop + fila.offsetHeight - lista.clientHeight;
    }
  }
}

// Lleva el tablero a la posición tras n jugadas. Mientras revisas no puedes mover.
async function irA(n) {
  n = Math.max(0, Math.min(n, aplicadas.length));
  if (n === vista || ocupado || enviando) return;
  ocupado = true;                         // que la consulta al servidor espere
  const anterior = vista;
  vista = n;
  tablero.activar(false);
  actualizarNavegacion();
  try {
    // Un paso adelante o atrás se anima (con la torre si es enroque)
    if (!reducirMovimiento && Math.abs(n - anterior) === 1) {
      const j = detalle[Math.max(n, anterior) - 1];
      const adelante = n > anterior;
      const fila = j.from[1];
      const pares = [[j.from, j.to]];
      if (j.flags.includes("k")) pares.push(["h" + fila, "f" + fila]);
      if (j.flags.includes("q")) pares.push(["a" + fila, "d" + fila]);
      await Promise.all(pares.map(([a, b]) => (adelante ? tablero.deslizar(a, b) : tablero.deslizar(b, a))));
    }
    tablero.cargar(posiciones[n]);
    marcarUltima(n ? aplicadas[n - 1] : null);
    tablero.marcarJaque();
    anuncio.textContent = describir(n) + (enVivo() ? ". Posición actual." : "");
  } finally {
    ocupado = false;
  }
  if (enVivo() && estado) tablero.activar(estado.estado === "jugando" && estado.turno === MI_COLOR);
}

botonesNav.inicio.addEventListener("click", () => irA(0));
botonesNav.anterior.addEventListener("click", () => irA(vista - 1));
botonesNav.siguiente.addEventListener("click", () => irA(vista + 1));
botonesNav.final.addEventListener("click", () => irA(aplicadas.length));
$("[data-volver]").addEventListener("click", () => irA(aplicadas.length));
lista.addEventListener("click", (evento) => {
  const boton = evento.target.closest("button[data-ply]");
  if (boton) irA(Number(boton.dataset.ply));
});

// Clic en el tablero mientras revisas (y la partida sigue): vuelves a la posición actual
$(".board").addEventListener("pointerdown", (evento) => {
  if (evento.button === 0 && !enVivo() && estado && estado.estado === "jugando") irA(aplicadas.length);
});

// Teclado: ← → una jugada, ↑ al inicio, ↓ a la posición actual
document.addEventListener("keydown", (evento) => {
  if (evento.altKey || evento.ctrlKey || evento.metaKey || !aplicadas.length) return;
  if (evento.target.closest("input, select, textarea, [contenteditable]")) return;
  const destino = { ArrowLeft: vista - 1, ArrowRight: vista + 1, ArrowUp: 0, ArrowDown: aplicadas.length }[evento.key];
  if (destino === undefined) return;
  evento.preventDefault();
  irA(destino);
});

/* ---------- Bucle: preguntar al servidor cada segundo ---------- */

async function ciclo() {
  clearTimeout(temporizador);
  let espera = CADA_MS;
  if (!ocupado && !document.hidden) {
    ocupado = true;
    try {
      await sincronizar(await pedirEstado());
    } catch (error) {
      ponerEstado("Sin conexión con el servidor. Reintentando…", "is-over");
      espera = error.message === "limite" ? 5000 : 3000;
    } finally {
      ocupado = false;
    }
  }
  if (!estado || estado.estado !== "terminada") temporizador = setTimeout(ciclo, espera);
}

// Pestaña oculta: no se pregunta. Al volver, se pregunta en el acto.
document.addEventListener("visibilitychange", () => { if (!document.hidden) ciclo(); });

/* ---------- Tus acciones ---------- */

// La llama TableroInteractivo cuando mueves (ya animado en tu pantalla)
async function enviarJugada(jugada) {
  ocupado = true;
  enviando = true;
  tablero.activar(false);
  const uci = jugada.from + jugada.to + (jugada.promotion || "");
  ponerEstado("Enviando jugada…", "is-thinking");
  try {
    const r = await enviar(URL_JUGADA, { uci, version: String(aplicadas.length) });
    if (r.ok && r.json) {
      aplicadas.push(uci);
      vista = aplicadas.length;
      ocupado = false;
      enviando = false;
      await sincronizar(r.json);
      return;
    }
    // Rechazada: se avisa y el tablero vuelve a lo que dice el servidor
    ponerEstado((r.json && r.json.error) || "El servidor ha rechazado la jugada.", "is-check");
  } catch {
    ponerEstado("No se pudo enviar la jugada. Reintentando…", "is-over");
  }
  aplicadas = [];               // fuerza a recolocar la posición del servidor
  ocupado = false;
  enviando = false;
  setTimeout(ciclo, 1200);
}

// Rendirse: pide confirmación con un segundo clic
let confirmar = null;
botonRendirse.addEventListener("click", async () => {
  if (!confirmar) {
    botonRendirse.textContent = "¿Seguro? Pulsa otra vez";
    confirmar = setTimeout(() => { botonRendirse.textContent = "Rendirse"; confirmar = null; }, 3000);
    return;
  }
  clearTimeout(confirmar);
  confirmar = null;
  botonRendirse.textContent = "Rendirse";
  const r = await enviar(URL_RENDIRSE, {});
  if (r.ok && r.json) await sincronizar(r.json);
});

$('[data-accion="ver"]').addEventListener("click", () => { panelFinal.hidden = true; });

/* ---------- Compartir el enlace ---------- */

const enlace = $("[data-enlace]");
if (enlace) {
  enlace.value = location.origin + enlace.value;
  // Con "localhost" el enlace no le sirve al rival: hay que usar la IP de este equipo
  if (["localhost", "127.0.0.1", "[::1]"].includes(location.hostname)) {
    $("[data-aviso-localhost]").hidden = false;
  }
  $("[data-copiar]").addEventListener("click", async () => {
    const aviso = $("[data-copiado]");
    // El portapapeles solo funciona en "contexto seguro" (HTTPS o localhost).
    // Por la red de clase (http://IP) no: entonces se selecciona para Ctrl+C.
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(enlace.value);
      aviso.textContent = "Enlace copiado.";
    } else {
      enlace.focus();
      enlace.select();
      aviso.textContent = "Enlace seleccionado: pulsa Ctrl+C para copiarlo.";
    }
  });
}

ciclo();
