// Шахматы в Telegram Mini App: цветная доска, игра с ботом (Stockfish на устройстве)
// и онлайн-игра с людьми (автоподбор и приглашения) через игровой сервер бота.
import { Chessground } from "./chessground.min.js";
import { Chess } from "./chess.js";

const tg = window.Telegram?.WebApp;
tg?.ready();
tg?.expand();

const params = new URLSearchParams(location.search);
const API = (params.get("api") || "").replace(/\/$/, "");
const BOT_USERNAME = params.get("bot") || "";
const START_PARAM = tg?.initDataUnsafe?.start_param || "";
const JOIN_CODE = params.get("join") || (START_PARAM.startsWith("join_") ? START_PARAM.slice(5) : "");
const START_MODE = params.get("mode") || "";
const ONLINE_AVAILABLE = Boolean(API && tg?.initData);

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
const settings = Object.assign({ level: "medium", color: "white", theme: "green", mode: "bot" }, load()?.settings);
let chess = new Chess();
let mode = "bot";            // "bot" или "online"
let playerColor = "white";
let orientation = "white";
let finished = false;
let engineBusy = false;
let online = null;           // { id, opponent: {name, rating}, opponentOnline }
let me = null;               // { id, name, rating, games } — приходит от сервера

// ---------- Движок ----------
let engine = null;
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

// ---------- Сервер (онлайн) ----------
let ws = null;
let wsReady = false;
let wsQueue = [];
let reconnectTimer = null;
let reconnectDelay = 1000;

function connect() {
  if (!ONLINE_AVAILABLE || ws) return;
  const url = API.replace(/^http/, "ws") + "/ws";
  ws = new WebSocket(url);
  ws.onopen = () => {
    ws.send(JSON.stringify({ type: "auth", initData: tg.initData }));
  };
  ws.onmessage = (e) => {
    let msg;
    try { msg = JSON.parse(e.data); } catch { return; }
    onServer(msg);
  };
  ws.onclose = () => {
    ws = null;
    wsReady = false;
    if (mode === "online" || lobbyOpen) {
      setStatus("Нет связи с сервером, переподключаюсь", true);
    }
    clearTimeout(reconnectTimer);
    reconnectTimer = setTimeout(connect, reconnectDelay);
    reconnectDelay = Math.min(reconnectDelay * 2, 15000);
  };
}

function send(payload) {
  if (wsReady && ws?.readyState === 1) ws.send(JSON.stringify(payload));
  else {
    wsQueue.push(payload);
    connect();
  }
}

function onServer(msg) {
  switch (msg.type) {
    case "auth_failed":
      showLobbyError("Не удалось войти. Закройте доску и откройте её снова из бота.");
      break;
    case "idle":
      if (msg.me) me = msg.me;
      if (!wsReady) {
        wsReady = true;
        reconnectDelay = 1000;
        const q = wsQueue;
        wsQueue = [];
        q.forEach((p) => ws.send(JSON.stringify(p)));
      }
      if (mode === "online" && online && !finished) {
        // сервер не знает про партию (например, перезапустился)
        finished = true;
        showResult("⚠️", "Партия прервана: сервер перезапустился.");
        syncBoard();
      }
      break;
    case "searching":
      showLobby("search");
      break;
    case "invite_created":
      showLobby("invite", msg.code);
      break;
    case "start":
      if (!wsReady) {
        wsReady = true;
        reconnectDelay = 1000;
        wsQueue = wsQueue.filter((p) => p.type === "move");
      }
      startOnlineGame(msg.game, msg.resumed);
      break;
    case "sync":
      if (msg.game) loadOnlineState(msg.game);
      break;
    case "move":
      if (mode !== "online") return;
      applyServerMove(msg.uci, msg.fen);
      break;
    case "end":
      if (mode !== "online") return;
      if (msg.game) loadOnlineState(msg.game, true);
      if (me && typeof msg.rating === "number") me.rating = msg.rating;
      finishOnline(msg.result, msg.reason, msg.ratingChange, msg.rating);
      break;
    case "top":
      renderTop(msg.players || [], msg.me);
      break;
    case "opponent_online":
      if (online) {
        online.opponentOnline = msg.online;
        renderInfo();
        if (!msg.online && !finished) setStatus(`Соперник отключился. Ждём ${msg.timeout || 120} сек.`);
      }
      break;
    case "draw_offer":
      $("draw-banner").classList.remove("hidden");
      haptic("warning");
      break;
    case "draw_declined":
      toast("Соперник отказался от ничьей");
      break;
    case "error":
      if (lobbyOpen) showLobbyError(msg.message);
      else toast(msg.message);
      break;
  }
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

function myTurn() {
  return (chess.turn() === "w" ? "white" : "black") === playerColor;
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
  const promotion = isPromotion ? await askPromotion(piece.color) : undefined;
  let move;
  try {
    move = chess.move({ from, to, promotion });
  } catch {
    syncBoard();
    return;
  }
  haptic("light");
  $("draw-banner").classList.add("hidden");
  if (mode === "online") {
    send({ type: "move", uci: move.from + move.to + (move.promotion || "") });
    syncBoard();
    return;
  }
  afterBotGameMove();
  if (!finished) botTurn();
}

async function botTurn() {
  engineBusy = true;
  syncBoard();
  setStatus("Бот думает", true);
  const started = Date.now();
  const uci = await engineMove(chess.fen());
  const wait = 350 - (Date.now() - started);
  if (wait > 0) await new Promise((r) => setTimeout(r, wait));
  engineBusy = false;
  if (finished || mode !== "bot" || !uci) {
    syncBoard();
    return;
  }
  try {
    chess.move({ from: uci.slice(0, 2), to: uci.slice(2, 4), promotion: uci[4] });
  } catch {
    const fallback = randomMove();
    if (fallback) chess.move({ from: fallback.slice(0, 2), to: fallback.slice(2, 4), promotion: fallback[4] });
  }
  afterBotGameMove();
}

function afterBotGameMove() {
  if (chess.isGameOver()) {
    finished = true;
    const loser = chess.turn() === "w" ? "white" : "black";
    if (chess.isCheckmate()) {
      const won = loser !== playerColor;
      showResult(won ? "🏆" : "😔", won ? "Мат! Вы победили!" : "Мат. Победил бот.");
      haptic(won ? "success" : "error");
    } else {
      showResult("🤝", `Ничья: ${drawReason()}.`);
    }
  }
  syncBoard();
}

function drawReason() {
  if (chess.isStalemate()) return "пат";
  if (chess.isInsufficientMaterial()) return "недостаточно фигур";
  if (chess.isThreefoldRepetition()) return "повторение позиции";
  if (chess.isDrawByFiftyMoves()) return "правило 50 ходов";
  return "ничья";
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

// ---------- Онлайн-партия ----------
function loadOnlineState(game, keepFinished = false) {
  const fresh = new Chess();
  for (const uci of game.moves) fresh.move({ from: uci.slice(0, 2), to: uci.slice(2, 4), promotion: uci[4] });
  chess = fresh;
  const opp = game.color === "white" ? game.black : game.white;
  const mine = game.color === "white" ? game.white : game.black;
  me = Object.assign(me || {}, { id: mine.id, name: mine.name, rating: mine.rating });
  online = { id: game.id, opponent: opp, opponentOnline: game.opponentOnline };
  if (!keepFinished) finished = game.finished;
  syncBoard();
}

function startOnlineGame(game, resumed) {
  const wasSame = mode === "online" && online?.id === game.id;
  mode = "online";
  engineBusy = false;
  pendingResolve = null;
  playerColor = game.color;
  if (!wasSame) orientation = playerColor;
  finished = false;
  hideLobby();
  $("setup").open && $("setup").close();
  $("result").classList.add("hidden");
  $("draw-banner").classList.add("hidden");
  applyMode();
  loadOnlineState(game);
  if (!resumed && !wasSame) {
    haptic("success");
    toast(`Партия началась! Вы играете ${playerColor === "white" ? "белыми" : "чёрными"}.`);
  }
}

function applyServerMove(uci, fen) {
  if (chess.fen() === fen) return; // это наш собственный ход вернулся от сервера
  try {
    chess.move({ from: uci.slice(0, 2), to: uci.slice(2, 4), promotion: uci[4] });
  } catch {
    send({ type: "hello" });
    return;
  }
  if (chess.fen() !== fen) chess.load(fen);
  $("draw-banner").classList.add("hidden");
  haptic("light");
  syncBoard();
}

function finishOnline(result, reason, ratingChange, newRating) {
  finished = true;
  $("draw-banner").classList.add("hidden");
  const myWin = (result === "1-0" && playerColor === "white") || (result === "0-1" && playerColor === "black");
  const reasons = {
    checkmate: "мат",
    resign: myWin ? "соперник сдался" : "вы сдались",
    abandoned: myWin ? "соперник покинул партию" : "вы слишком долго отсутствовали",
    agreement: "по соглашению",
    stalemate: "пат",
    insufficient_material: "недостаточно фигур",
    threefold_repetition: "повторение позиции",
    fivefold_repetition: "повторение позиции",
    fifty_moves: "правило 50 ходов",
    seventyfive_moves: "правило 75 ходов",
  };
  const why = reasons[reason] || reason;
  if (result === "1/2-1/2") showResult("🤝", `Ничья: ${why}.`);
  else if (myWin) {
    showResult("🏆", `Победа! (${why})`);
    haptic("success");
  } else {
    showResult("😔", `Поражение (${why}).`);
    haptic("error");
  }
  if (typeof ratingChange === "number" && typeof newRating === "number") {
    const el = $("rating-change");
    el.textContent = `Рейтинг: ${newRating} (${ratingChange >= 0 ? "+" : ""}${ratingChange})`;
    el.className = "rating-change " + (ratingChange > 0 ? "up" : ratingChange < 0 ? "down" : "");
  }
  syncBoard();
}

// ---------- Рейтинг ----------
function openTop() {
  $("top-list").innerHTML = '<li class="empty">Загрузка…</li>';
  $("top-me").textContent = "";
  if (!$("top").open) $("top").showModal();
  send({ type: "top" });
}

function renderTop(players, my) {
  const medals = { 1: "🥇", 2: "🥈", 3: "🥉" };
  const list = $("top-list");
  if (!players.length) {
    list.innerHTML = '<li class="empty">Пока никого нет. Сыграйте онлайн-партию и станьте первым!</li>';
  } else {
    list.innerHTML = players.map((p, i) => `
      <li class="${my && p.id === my.id ? "me" : ""}">
        <span class="pos">${medals[i + 1] || i + 1}</span>
        <span class="nm">${escapeHtml(p.name)}<small>${p.wins} побед · ${p.draws} ничьих · ${p.losses} поражений</small></span>
        <span class="rt">${p.rating}</span>
      </li>`).join("");
  }
  if (my) {
    $("top-me").innerHTML = my.rank
      ? `Ваш рейтинг: <b>${my.rating}</b> · место ${my.rank}`
      : `Ваш рейтинг: <b>${my.rating}</b><br><small>Сыграйте онлайн-партию, чтобы попасть в таблицу</small>`;
  }
}

$("open-top").onclick = openTop;
$("top-close").onclick = () => $("top").close();

// ---------- Лобби: поиск и приглашения ----------
let lobbyOpen = false;
let lobbyKind = "";
let inviteLink = "";

function showLobby(kind, code) {
  lobbyOpen = true;
  lobbyKind = kind;
  $("lobby").classList.remove("hidden");
  $("lobby-spinner").classList.remove("hidden");
  const isInvite = kind === "invite";
  inviteLink = code ? (BOT_USERNAME ? `https://t.me/${BOT_USERNAME}?start=join_${code}` : code) : "";
  $("lobby-title").textContent = kind === "search" ? "Ищем соперника…" : kind === "invite" ? "Ждём друга…" : "Подключение…";
  $("lobby-hint").textContent = kind === "search"
    ? "Партия начнётся, как только найдётся игрок."
    : isInvite ? "Отправьте ссылку другу. Партия начнётся, когда он её откроет. Доску можно закрыть, я пришлю сообщение." : "";
  $("invite-link").textContent = inviteLink;
  $("invite-link").classList.toggle("hidden", !isInvite || !inviteLink);
  $("invite-share").classList.toggle("hidden", !isInvite || !inviteLink);
  $("invite-copy").classList.toggle("hidden", !isInvite || !inviteLink);
}

function showLobbyError(text) {
  showLobby("error");
  $("lobby-spinner").classList.add("hidden");
  $("lobby-title").textContent = "😕 " + text;
}

function hideLobby() {
  lobbyOpen = false;
  $("lobby").classList.add("hidden");
}

$("lobby-cancel").onclick = () => {
  if (lobbyKind === "search" || lobbyKind === "invite") send({ type: "cancel" });
  hideLobby();
  openSetup();
};
$("invite-share").onclick = () => {
  const text = "Сыграем в шахматы? ♟ Жми на ссылку, чтобы начать партию со мной.";
  const url = `https://t.me/share/url?url=${encodeURIComponent(inviteLink)}&text=${encodeURIComponent(text)}`;
  if (tg?.openTelegramLink) tg.openTelegramLink(url);
  else window.open(url, "_blank");
};
$("invite-copy").onclick = async () => {
  try {
    await navigator.clipboard.writeText(inviteLink);
    toast("Ссылка скопирована");
  } catch {
    toast("Выделите ссылку и скопируйте её");
  }
};

// ---------- Интерфейс ----------
function setStatus(text, thinking = false) {
  const el = $("status");
  el.textContent = text;
  el.classList.toggle("thinking", thinking);
}

let toastTimer = null;
function toast(text) {
  setStatus(text);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => renderInfo(), 2500);
}

function applyMode() {
  const isOnline = mode === "online";
  $("btn-undo").classList.toggle("hidden", isOnline);
  $("btn-draw").classList.toggle("hidden", !isOnline);
  $("btn-new").classList.toggle("hidden", isOnline);
  document.querySelector(".actions").classList.toggle("online", isOnline);
  document.querySelector("#top-player .avatar").textContent = isOnline ? "👤" : "🤖";
}

function renderInfo() {
  if (mode === "online" && online) {
    const name = escapeHtml(online.opponent?.name || "Соперник");
    const rt = online.opponent?.rating ? `<span class="rt-small">${online.opponent.rating}</span>` : "";
    $("top-name").innerHTML = `${name}${rt}<span class="dot ${online.opponentOnline ? "" : "off"}"></span>`;
  } else {
    $("top-name").textContent = `Бот (${LEVELS[settings.level].title})`;
  }
  const myRt = mode === "online" && me?.rating ? ` · ${me.rating}` : "";
  $("bottom-name").textContent = (playerColor === "white" ? "Вы · белые" : "Вы · чёрные") + myRt;

  const counts = { w: { p: 8, n: 2, b: 2, r: 2, q: 1 }, b: { p: 8, n: 2, b: 2, r: 2, q: 1 } };
  for (const row of chess.board()) for (const sq of row) if (sq && sq.type !== "k") counts[sq.color][sq.type]--;
  const lost = (c) => Object.entries(counts[c]).flatMap(([t, n]) => Array(Math.max(0, n)).fill(GLYPHS[c][t])).join("");
  const material = (c) => Object.entries(counts[c]).reduce((s, [t, n]) => s + Math.max(0, n) * VALUES[t], 0);
  const mine = playerColor === "white" ? "w" : "b";
  const opp = mine === "w" ? "b" : "w";
  const diff = material(opp) - material(mine);
  $("bottom-captured").textContent = lost(opp) + (diff > 0 ? ` +${diff}` : "");
  $("top-captured").textContent = lost(mine) + (diff < 0 ? ` +${-diff}` : "");

  const hist = chess.history();
  const verbose = chess.history({ verbose: true });
  let html = "";
  for (let i = 0; i < verbose.length; i += 2) {
    const w = verbose[i], b = verbose[i + 1];
    html += `<div class="mv"><b>${i / 2 + 1}.</b><span>⚪ ${describeMove(w)}</span><span>${b ? "⚫ " + describeMove(b) : ""}</span></div>`;
  }
  $("moves").innerHTML = html;
  $("moves").scrollTop = $("moves").scrollHeight;

  $("btn-undo").disabled = finished || engineBusy || hist.length < (playerColor === "white" ? 1 : 2);
  $("btn-resign").disabled = finished;
  $("btn-draw").disabled = finished;

  if (!engineBusy) {
    if (finished) setStatus("Партия окончена");
    else if (mode === "online" && online && !online.opponentOnline && !myTurn()) setStatus("Соперник не в сети, ждём…");
    else if (myTurn()) setStatus(chess.inCheck() ? "Шах! Ваш ход" : "Ваш ход");
    else setStatus(mode === "online" ? "Ход соперника" : "Ход бота", mode === "online");
  }
}

// Ход по-русски: «Конь G1 → F3», «Пешка E4 × Конь D5», «Рокировка (короткая)»
const RU_PIECES = { p: "Пешка", n: "Конь", b: "Слон", r: "Ладья", q: "Ферзь", k: "Король" };
function describeMove(m) {
  const sq = (s) => s.toUpperCase();
  let text;
  if (m.san.startsWith("O-O-O")) text = "Рокировка (длинная)";
  else if (m.san.startsWith("O-O")) text = "Рокировка (короткая)";
  else {
    text = `${RU_PIECES[m.piece]} ${sq(m.from)} ${m.captured ? "×" : "→"} ${sq(m.to)}`;
    if (m.captured) text += ` (${RU_PIECES[m.captured].toLowerCase()})`;
    if (m.promotion) text += `, стала: ${RU_PIECES[m.promotion].toLowerCase()}`;
  }
  if (m.san.endsWith("#")) text += ", мат";
  else if (m.san.endsWith("+")) text += ", шах";
  return text;
}

function escapeHtml(s) {
  return s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function showResult(icon, text) {
  $("rating-change").className = "rating-change hidden";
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
function newBotGame() {
  mode = "bot";
  online = null;
  chess = new Chess();
  finished = false;
  engineBusy = false;
  pendingResolve = null;
  playerColor = settings.color === "random" ? (Math.random() < 0.5 ? "white" : "black") : settings.color;
  orientation = playerColor;
  $("result").classList.add("hidden");
  $("promotion").classList.add("hidden");
  $("draw-banner").classList.add("hidden");
  applyMode();
  applyTheme();
  syncBoard();
  if (playerColor === "black") botTurn();
}

function setSetupMode(m) {
  if (m !== "bot" && !ONLINE_AVAILABLE) m = "bot";
  settings.mode = m;
  document.querySelectorAll(".mode").forEach((b) => b.classList.toggle("on", b.dataset.mode === m));
  document.querySelectorAll(".bot-only").forEach((el) => el.classList.toggle("hidden", m !== "bot"));
  $("start").textContent = m === "bot" ? "Играть" : m === "find" ? "Найти соперника" : "Создать приглашение";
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
  document.querySelectorAll(".mode").forEach((b) => {
    b.disabled = b.dataset.mode !== "bot" && !ONLINE_AVAILABLE;
    b.onclick = () => setSetupMode(b.dataset.mode);
  });
  $("online-off").classList.toggle("hidden", ONLINE_AVAILABLE);
  $("open-top").classList.toggle("hidden", !ONLINE_AVAILABLE);
  setSetupMode(settings.mode || "bot");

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
      applyTheme();
    };
    themes.appendChild(b);
  }
  if (!dlg.open) dlg.showModal();
}

$("start").onclick = (e) => {
  e.preventDefault();
  $("setup").close();
  applyTheme();
  save();
  if (settings.mode === "find") {
    showLobby("search");
    send({ type: "find" });
  } else if (settings.mode === "invite") {
    showLobby("connecting");
    send({ type: "invite" });
  } else {
    newBotGame();
  }
};
$("btn-new").onclick = openSetup;
$("result-new").onclick = () => {
  $("result").classList.add("hidden");
  if (mode === "online") {
    mode = "bot";
    online = null;
    applyMode();
  }
  openSetup();
};
$("btn-flip").onclick = () => {
  orientation = orientation === "white" ? "black" : "white";
  ground.set({ orientation });
};
$("btn-resign").onclick = () => {
  if (finished) return;
  const doResign = () => {
    if (mode === "online") {
      send({ type: "resign" });
      return;
    }
    finished = true;
    engineBusy = false;
    pendingResolve = null;
    showResult("🏳️", "Вы сдались. Победил бот.");
    syncBoard();
  };
  if (tg?.showConfirm) tg.showConfirm("Сдаться?", (ok) => ok && doResign());
  else if (confirm("Сдаться?")) doResign();
};
$("btn-draw").onclick = () => {
  if (finished || mode !== "online") return;
  send({ type: "draw_offer" });
  toast("Предложение ничьей отправлено");
};
$("draw-accept").onclick = () => {
  $("draw-banner").classList.add("hidden");
  send({ type: "draw_answer", accept: true });
};
$("draw-decline").onclick = () => {
  $("draw-banner").classList.add("hidden");
  send({ type: "draw_answer", accept: false });
};
$("btn-undo").onclick = () => {
  if (finished || engineBusy || mode !== "bot") return;
  chess.undo();
  if (!myTurn()) chess.undo();
  syncBoard();
};

// ---------- Сохранение (только игра с ботом) ----------
function save() {
  try {
    const data = { settings };
    if (mode === "bot") Object.assign(data, { pgn: chess.pgn(), playerColor, finished });
    else Object.assign(data, load() || {}, { settings });
    localStorage.setItem(STORAGE_KEY, JSON.stringify(data));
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
applyMode();
connect(); // если идёт онлайн-партия, сервер сам её вернёт

if (JOIN_CODE && ONLINE_AVAILABLE) {
  showLobby("connecting");
  $("lobby-title").textContent = "Подключаемся к партии…";
  send({ type: "join", code: JOIN_CODE });
} else if (START_MODE === "top" && ONLINE_AVAILABLE) {
  syncBoard();
  openSetup();
  openTop();
} else if ((START_MODE === "find" || START_MODE === "invite") && ONLINE_AVAILABLE) {
  settings.mode = START_MODE;
  if (START_MODE === "find") {
    showLobby("search");
    send({ type: "find" });
  } else {
    showLobby("connecting");
    send({ type: "invite" });
  }
} else {
  const saved = load();
  if (saved?.pgn && !saved.finished) {
    try {
      chess.loadPgn(saved.pgn);
      playerColor = saved.playerColor || "white";
      orientation = playerColor;
      syncBoard();
      if (!myTurn()) botTurn();
    } catch {
      openSetup();
    }
  } else {
    syncBoard();
    openSetup();
  }
}
