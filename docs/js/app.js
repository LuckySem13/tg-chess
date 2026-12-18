// Шахматы в Telegram Mini App: цветная доска, игра против Stockfish прямо на устройстве.
import { Chessground } from "./chessground.min.js";
import { Chess } from "./chess.js";

const tg = window.Telegram?.WebApp;
tg?.ready();
tg?.expand();

const THEMES = {
  green: { title: "Зелёная", light: "#eeeed2", dark: "#769656" },
  brown: { title: "Деревянная", light: "#f0d9b5", dark: "#b58863" },
  blue: { title: "Синяя", light: "#dee3e6", dark: "#7396b4" },
  purple: { title: "Фиолетовая", light: "#efe6f7", dark: "#9173b4" },
  coral: { title: "Коралловая", light: "#f6e3d6", dark: "#d9776a" },
  night: { title: "Ночная", light: "#9ea7b3", dark: "#4b5563" },
};

// Skill Level Stockfish (0..20) и время на ход в миллисекундах
const LEVELS = {
  easy: { title: "лёгкий", skill: 0, movetime: 150, depth: 2 },
  medium: { title: "средний", skill: 8, movetime: 500, depth: 8 },
  hard: { title: "сложный", skill: 20, movetime: 1500, depth: 0 },
};

const PIECE_NAMES = { p: "pawn", n: "knight", b: "bishop", r: "rook", q: "queen", k: "king" };
const VALUES = { p: 1, n: 3, b: 3, r: 5, q: 9, k: 0 };
const GLYPHS = { w: { p: "♙", n: "♘", b: "♗", r: "♖", q: "♕" }, b: { p: "♟", n: "♞", b: "♝", r: "♜", q: "♛" } };
const STORAGE_KEY = "tg-chess-v1";

const $ = (id) => document.getElementById(id);

// ---------- Состояние ----------
const settings = Object.assign({ level: "medium", color: "white", theme: "green" }, load()?.settings);
let chess = new Chess();
let playerColor = "white";
let orientation = "white";
let finished = false;
let engineBusy = false;

// ---------- Движок ----------
let engine = null;
let engineReady = false;
let pendingResolve = null;

function startEngine() {
  try {
    engine = new Worker("engine/stockfish-19-lite-single.js");
  } catch (e) {
    console.warn("Stockfish недоступен", e);
    engine = null;
    return;
  }
  engine.onmessage = (e) => {
    const line = typeof e.data === "string" ? e.data : "";
    if (line === "uciok") engine.postMessage("isready");
    if (line === "readyok") engineReady = true;
    if (line.startsWith("bestmove") && pendingResolve) {
      const move = line.split(" ")[1];
      const r = pendingResolve;
      pendingResolve = null;
      r(move && move !== "(none)" ? move : null);
    }
  };
  engine.onerror = (e) => {
    console.warn("Ошибка движка", e);
    engine = null;
  };
  engine.postMessage("uci");
}

function engineMove(fen) {
  const lvl = LEVELS[settings.level];
  if (!engine) return Promise.resolve(randomMove());
  return new Promise((resolve) => {
    pendingResolve = resolve;
    engine.postMessage("ucinewgame");
    engine.postMessage(`setoption name Skill Level value ${lvl.skill}`);
    engine.postMessage(`position fen ${fen}`);
    engine.postMessage(lvl.depth ? `go depth ${lvl.depth} movetime ${lvl.movetime}` : `go movetime ${lvl.movetime}`);
    // страховка, если движок не ответил
    setTimeout(() => {
      if (pendingResolve === resolve) {
        pendingResolve = null;
        resolve(randomMove());
      }
    }, lvl.movetime + 8000);
  });
}

function randomMove() {
  const moves = chess.moves({ verbose: true });
  if (!moves.length) return null;
  const m = moves[Math.floor(Math.random() * moves.length)];
  return m.from + m.to + (m.promotion || "");
}

// ---------- Доска ----------
const ground = Chessground($("board"), {
  fen: chess.fen(),
  orientation,
  coordinates: true,
  animation: { enabled: true, duration: 200 },
  highlight: { lastMove: true, check: true },
  movable: { free: false, color: "white", showDests: true, events: { after: onUserMove } },
  draggable: { enabled: true, showGhost: true },
  premovable: { enabled: false },
});

function legalDests() {
  const dests = new Map();
  for (const m of chess.moves({ verbose: true })) {
    if (!dests.has(m.from)) dests.set(m.from, []);
    dests.get(m.from).push(m.to);
  }
  return dests;
}

function syncBoard() {
  const turn = chess.turn() === "w" ? "white" : "black";
  const history = chess.history({ verbose: true });
  const last = history[history.length - 1];
  const canMove = !finished && !engineBusy && turn === playerColor;
  ground.set({
    fen: chess.fen(),
    orientation,
    turnColor: turn,
    check: chess.inCheck() ? turn : false,
    lastMove: last ? [last.from, last.to] : undefined,
    movable: { color: canMove ? playerColor : undefined, dests: canMove ? legalDests() : new Map() },
  });
  renderInfo();
  save();
}

function applyTheme() {
  const t = THEMES[settings.theme] || THEMES.green;
  document.documentElement.style.setProperty("--light", t.light);
  document.documentElement.style.setProperty("--dark", t.dark);
}

// ---------- Ходы ----------
async function onUserMove(from, to) {
  const piece = chess.get(from);
  const isPromotion = piece?.type === "p" && (to[1] === "8" || to[1] === "1");
  let promotion;
  if (isPromotion) {
    promotion = await askPromotion(piece.color);
  }
  try {
    chess.move({ from, to, promotion });
  } catch {
    syncBoard();
    return;
  }
  haptic("light");
  afterMove();
  if (!finished) botTurn();
}

async function botTurn() {
  engineBusy = true;
  syncBoard();
  setStatus("Бот думает", true);
  const started = Date.now();
  const uci = await engineMove(chess.fen());
  const wait = 350 - (Date.now() - started); // маленькая пауза, чтобы ход было видно
  if (wait > 0) await new Promise((r) => setTimeout(r, wait));
  engineBusy = false;
  if (finished || !uci) {
    syncBoard();
    return;
  }
  try {
    chess.move({ from: uci.slice(0, 2), to: uci.slice(2, 4), promotion: uci[4] });
  } catch {
    const fallback = randomMove();
    if (fallback) chess.move({ from: fallback.slice(0, 2), to: fallback.slice(2, 4), promotion: fallback[4] });
  }
  afterMove();
}

function afterMove() {
  if (chess.isGameOver()) {
    finished = true;
    const loser = chess.turn() === "w" ? "white" : "black";
    if (chess.isCheckmate()) {
      const won = loser !== playerColor;
      showResult(won ? "🏆" : "😔", won ? "Мат! Вы победили!" : "Мат. Победил бот.");
      haptic(won ? "success" : "error");
    } else {
      let reason = "ничья";
      if (chess.isStalemate()) reason = "пат";
      else if (chess.isInsufficientMaterial()) reason = "недостаточно фигур";
      else if (chess.isThreefoldRepetition()) reason = "повторение позиции";
      else if (chess.isDrawByFiftyMoves()) reason = "правило 50 ходов";
      showResult("🤝", `Ничья: ${reason}.`);
    }
  }
  syncBoard();
}

function askPromotion(color) {
  return new Promise((resolve) => {
    const box = $("promotion");
    box.innerHTML = "";
    for (const p of ["q", "r", "b", "n"]) {
      const btn = document.createElement("button");
      btn.className = "cg-wrap";
      const pc = document.createElement("piece");
      pc.className = `${PIECE_NAMES[p]} ${color === "w" ? "white" : "black"}`;
      btn.appendChild(pc);
      btn.onclick = () => {
        box.classList.add("hidden");
        resolve(p);
      };
      box.appendChild(btn);
    }
    box.classList.remove("hidden");
  });
}

// ---------- Интерфейс ----------
function setStatus(text, thinking = false) {
  const el = $("status");
  el.textContent = text;
  el.classList.toggle("thinking", thinking);
}

function renderInfo() {
  const lvl = LEVELS[settings.level];
  $("top-name").textContent = `Бот (${lvl.title})`;
  $("bottom-name").textContent = playerColor === "white" ? "Вы · белые" : "Вы · чёрные";

  // взятые фигуры и перевес
  const counts = { w: { p: 8, n: 2, b: 2, r: 2, q: 1 }, b: { p: 8, n: 2, b: 2, r: 2, q: 1 } };
  for (const row of chess.board()) for (const sq of row) if (sq && sq.type !== "k") counts[sq.color][sq.type]--;
  const lost = (c) => Object.entries(counts[c]).flatMap(([t, n]) => Array(Math.max(0, n)).fill(GLYPHS[c][t])).join("");
  const material = (c) => Object.entries(counts[c]).reduce((s, [t, n]) => s + Math.max(0, n) * VALUES[t], 0);
  const me = playerColor === "white" ? "w" : "b";
  const bot = me === "w" ? "b" : "w";
  const diff = material(bot) - material(me); // сколько потерял бот минус сколько потерял я
  $("bottom-captured").textContent = lost(bot) + (diff > 0 ? ` +${diff}` : "");
  $("top-captured").textContent = lost(me) + (diff < 0 ? ` +${-diff}` : "");

  // список ходов
  const hist = chess.history();
  let html = "";
  for (let i = 0; i < hist.length; i += 2) {
    html += `<span><b>${i / 2 + 1}.</b> ${hist[i]}${hist[i + 1] ? " " + hist[i + 1] : ""}</span>`;
  }
  $("moves").innerHTML = html;
  $("moves").scrollTop = $("moves").scrollHeight;

  $("btn-undo").disabled = finished || engineBusy || hist.length < (playerColor === "white" ? 1 : 2);
  $("btn-resign").disabled = finished;

  if (!engineBusy) {
    if (finished) setStatus("Партия окончена");
    else if (chess.inCheck()) setStatus("Шах! Ваш ход");
    else setStatus("Ваш ход");
  }
}

function showResult(icon, text) {
  $("result-icon").textContent = icon;
  $("result-text").textContent = text;
  $("result").classList.remove("hidden");
}

function haptic(kind) {
  try {
    if (["success", "error", "warning"].includes(kind)) tg?.HapticFeedback?.notificationOccurred(kind);
    else tg?.HapticFeedback?.impactOccurred(kind);
  } catch {}
}

// ---------- Новая партия ----------
function newGame() {
  chess = new Chess();
  finished = false;
  engineBusy = false;
  pendingResolve = null;
  playerColor = settings.color === "random" ? (Math.random() < 0.5 ? "white" : "black") : settings.color;
  orientation = playerColor;
  $("result").classList.add("hidden");
  $("promotion").classList.add("hidden");
  applyTheme();
  syncBoard();
  if (playerColor === "black") botTurn();
}

function openSetup() {
  const dlg = $("setup");
  for (const seg of dlg.querySelectorAll(".seg")) {
    const name = seg.dataset.name;
    for (const b of seg.querySelectorAll("button")) {
      b.classList.toggle("on", b.dataset.value === settings[name]);
      b.onclick = () => {
        settings[name] = b.dataset.value;
        seg.querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));
      };
    }
  }
  const themes = $("themes");
  themes.innerHTML = "";
  for (const [key, t] of Object.entries(THEMES)) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "theme" + (key === settings.theme ? " on" : "");
    b.innerHTML = `<div class="sw" style="--l:${t.light};--d:${t.dark}"></div>${t.title}`;
    b.onclick = () => {
      settings.theme = key;
      themes.querySelectorAll(".theme").forEach((x) => x.classList.toggle("on", x === b));
      applyTheme(); // доска на фоне сразу меняет цвет
    };
    themes.appendChild(b);
  }
  dlg.showModal();
}

$("start").onclick = () => {
  $("setup").close();
  newGame();
};
$("btn-new").onclick = openSetup;
$("result-new").onclick = openSetup;
$("btn-flip").onclick = () => {
  orientation = orientation === "white" ? "black" : "white";
  ground.set({ orientation });
};
$("btn-resign").onclick = () => {
  if (finished) return;
  finished = true;
  engineBusy = false;
  pendingResolve = null;
  showResult("🏳️", "Вы сдались. Победил бот.");
  syncBoard();
};
$("btn-undo").onclick = () => {
  if (finished || engineBusy) return;
  chess.undo(); // ход бота
  if (chess.turn() !== (playerColor === "white" ? "w" : "b")) chess.undo(); // свой ход
  syncBoard();
};

// ---------- Сохранение ----------
function save() {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify({ settings, pgn: chess.pgn(), playerColor, finished }));
  } catch {}
}
function load() {
  try {
    return JSON.parse(localStorage.getItem(STORAGE_KEY) || "null");
  } catch {
    return null;
  }
}

// ---------- Старт ----------
startEngine();
applyTheme();
const saved = load();
if (saved?.pgn && !saved.finished) {
  try {
    chess.loadPgn(saved.pgn);
    playerColor = saved.playerColor || "white";
    orientation = playerColor;
    syncBoard();
    if (chess.turn() !== (playerColor === "white" ? "w" : "b")) botTurn();
  } catch {
    openSetup();
  }
} else {
  syncBoard();
  openSetup();
}
