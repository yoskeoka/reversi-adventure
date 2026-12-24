import "./style.css";

type Color = "black" | "white";
type Opening = { kind: "standard" } | { kind: "xot"; list: "large" | "small"; notation: string };
type Player = { id: string; label?: string; available?: boolean; reason?: string };
type Table32Opening = "model" | "dictionary";
type SearchSettings = { id: string; openingDepth: number; midgameDepth: number; exact: number; table32Opening?: Table32Opening };
type Seat = { id: string; openingDepth?: number; midgameDepth?: number; exact?: number; table32Opening?: Table32Opening; advisor?: SearchSettings | null };
type CandidateObservation = {
  opponent_legal_moves: number;
  opponent_corners: string[];
  flipped_discs: number;
  openness: number;
  next: "opponent_move" | "opponent_pass" | "game_over";
};
type ScoreUnit = "disc_margin" | "evaluation_points";
type AdvisorScore = { move: string; value: number; exact?: boolean; unit?: ScoreUnit; observation?: CandidateObservation };
type StrategicDisplay = {
  value: string;
  unit: "差" | "石";
  label: string;
  observation: CandidateObservation;
};
type AdvisorState = {
  pending: boolean; scores: AdvisorScore[] | null; error: string | null; seat: "B" | "W" | null;
  currentValue?: { value: number; exact: boolean; unit: ScoreUnit };
};
type Snapshot = {
  sessionId: string;
  revision: number;
  board: string[] | string;
  turn: Color | "B" | "W" | null;
  legal: string[];
  black: Seat;
  white: Seat;
  opening: Opening;
  counts: { B: number; W: number };
  thinkingTimeMs: { B: number; W: number };
  lastMove?: { side: "B" | "W"; move: string } | null;
  lastPass?: Color | string | null;
  thinking?: boolean | Color | null;
  result?: "B" | "W" | "draw" | null;
  error?: string | null;
  recoverable?: boolean;
  identities?: Record<string, unknown>;
  advisor?: AdvisorState | null;
};
type ServerMessage =
  | { type: "catalog"; players: Player[]; limits?: { openingDepth?: [number, number]; midgameDepth?: [number, number]; exact?: [number, number] } }
  | { type: "snapshot"; snapshot: Snapshot; token?: string }
  | { type: "error"; error?: string; message?: string; request?: "start" | "resume"; replaced?: boolean };

const tokenKey = "reversi-ai-playground-token";
const searchingPlayers = ["strategic", "novice", "trained-baseline", "table32", "oracle"];
const openingLabels = { model: "部分モデルの通常評価", dictionary: "辞書" };
function openingSetting(name: string) {
  return `<label class="table32-opening" hidden>未学習の序盤評価 <select name="${name}"><option value="model">${openingLabels.model}</option><option value="dictionary">${openingLabels.dictionary}</option></select></label>`;
}
const app = document.querySelector<HTMLDivElement>("#app")!;
app.innerHTML = `
  <main class="shell">
    <header class="masthead"><div><p class="eyebrow">LOCAL DEVELOPMENT</p><h1>Reversi AI Playground</h1></div><p id="connection" role="status">接続中…</p></header>
    <section class="setup" aria-labelledby="setup-title">
      <div class="section-heading"><h2 id="setup-title">新しい対局</h2><p>設定は次の対局から適用されます。</p></div>
      <div class="seats">
        <fieldset data-seat="black"><legend><span class="disc black"></span> 黒</legend><label>対局者 <select name="player"></select></label><div class="ai-settings search-settings"><label>序盤探索深さ（1〜20手） <input name="openingDepth" type="number" min="1" max="12" value="4"></label><label>中盤探索深さ（21〜60手） <input name="midgameDepth" type="number" min="1" max="16" value="4"></label><label>完全読み開始空き数 <input name="exact" type="number" min="0" max="30" value="12"></label>${openingSetting("table32Opening")}</div><div class="advisor-settings"><label>Human Advisor <select name="advisor"></select></label><div class="ai-settings advisor-search-settings"><label>序盤探索深さ（1〜20手） <input name="advisorOpeningDepth" type="number" min="1" max="12" value="4"></label><label>中盤探索深さ（21〜60手） <input name="advisorMidgameDepth" type="number" min="1" max="16" value="4"></label><label>完全読み開始空き数 <input name="advisorExact" type="number" min="0" max="30" value="12"></label>${openingSetting("advisorTable32Opening")}</div></div></fieldset>
        <fieldset data-seat="white"><legend><span class="disc white"></span> 白</legend><label>対局者 <select name="player"></select></label><div class="ai-settings search-settings"><label>序盤探索深さ（1〜20手） <input name="openingDepth" type="number" min="1" max="12" value="4"></label><label>中盤探索深さ（21〜60手） <input name="midgameDepth" type="number" min="1" max="16" value="4"></label><label>完全読み開始空き数 <input name="exact" type="number" min="0" max="30" value="12"></label>${openingSetting("table32Opening")}</div><div class="advisor-settings"><label>Human Advisor <select name="advisor"></select></label><div class="ai-settings advisor-search-settings"><label>序盤探索深さ（1〜20手） <input name="advisorOpeningDepth" type="number" min="1" max="12" value="4"></label><label>中盤探索深さ（21〜60手） <input name="advisorMidgameDepth" type="number" min="1" max="16" value="4"></label><label>完全読み開始空き数 <input name="advisorExact" type="number" min="0" max="30" value="12"></label>${openingSetting("advisorTable32Opening")}</div></div></fieldset>
      </div>
      <div class="start-row">
        <label>開始局面 <select id="opening"><option value="standard">通常</option><option value="xot">XOT（large）</option><option value="xot-small">XOT（small）</option></select></label>
        <label>Random seed（任意）<input id="seed" inputmode="numeric" pattern="[0-9]*" placeholder="固定する場合に入力"></label>
        <button id="start" type="button" disabled>対局を開始</button>
      </div>
    </section>
    <section class="game" aria-label="対局">
      <div class="board-panel"><div class="board-labels" aria-hidden="true"><span></span><span>a</span><span>b</span><span>c</span><span>d</span><span>e</span><span>f</span><span>g</span><span>h</span></div><div class="board-with-ranks"><div class="ranks" aria-hidden="true"><span>1</span><span>2</span><span>3</span><span>4</span><span>5</span><span>6</span><span>7</span><span>8</span></div><div id="board" class="board" role="group" aria-label="Reversi 盤面"></div></div></div>
      <aside class="game-info"><p class="eyebrow">CURRENT GAME</p><h2 id="turn">対局を開始してください</h2><p id="activity" class="activity" aria-live="polite"></p><div class="score"><p><span class="disc black"></span> 黒 <strong id="black-count">2</strong></p><p><span class="disc white"></span> 白 <strong id="white-count">2</strong></p></div>
        <p id="current-evaluation" class="advisor-status" hidden></p>
        <ul id="advisor-legend" hidden>
          <li id="heuristic-legend" hidden>差 — 探索候補内の最高評価との差（評価点）。0 はその中の最高評価。</li>
          <li id="exact-legend" hidden>石 — 完全読みの石差（手番側）。</li>
        </ul>
        <section id="candidate-panel" aria-labelledby="candidate-title" hidden>
          <h3 id="candidate-title">候補手の解説</h3>
          <div id="candidate-buttons" class="candidate-buttons" role="group" aria-label="解説を読む候補手"></div>
          <div id="candidate-detail" aria-live="polite" aria-atomic="true">
            <p id="candidate-coordinate"></p>
            <p id="candidate-search" class="advisor-status"></p>
            <p id="candidate-observation-heading"></p>
            <dl id="candidate-observations" hidden>
              <dt>相手の合法手</dt><dd id="candidate-replies"></dd>
              <dt>返した石</dt><dd id="candidate-flips"></dd>
              <dt>開放度</dt><dd id="candidate-openness"></dd>
            </dl>
            <p id="candidate-corners" class="advisor-status"></p>
          </div>
        </section>
        <dl><dt>開始局面</dt><dd id="game-opening">—</dd><dt>黒</dt><dd><span id="black-seat">—</span> <span id="black-advisor-status" class="advisor-status" role="status"></span></dd><dt>白</dt><dd><span id="white-seat">—</span> <span id="white-advisor-status" class="advisor-status" role="status"></span></dd><dt>黒の総思考時間</dt><dd id="black-thinking-time">0.0 秒</dd><dt>白の総思考時間</dt><dd id="white-thinking-time">0.0 秒</dd><dt>最後の着手</dt><dd id="last-move">—</dd></dl><p id="result" class="result" role="status"></p><p id="advisor-error" class="error" role="alert"></p><p id="error" class="error" role="alert"></p><details><summary>実行情報</summary><pre id="identities">—</pre></details></aside>
    </section>
  </main>`;

const connection = byId("connection");
const startButton = byId("start") as HTMLButtonElement;
const board = byId("board");
const fields = Object.fromEntries((["black", "white"] as const).map((color) => [color, document.querySelector<HTMLFieldSetElement>(`[data-seat="${color}"]`)!])) as Record<Color, HTMLFieldSetElement>;
const cells: HTMLButtonElement[] = [];
let socket: WebSocket | undefined;
let snapshot: Snapshot | undefined;
let players: Player[] = [];
let reconnectTimer: number | undefined;
let intentionalClose = false;
let candidatePosition: string | undefined;
let candidateScores: Map<string, StrategicDisplay> | null = null;
let inspectedMove: string | undefined;
let startingGame = false;
let submittingMove = false;

for (let row = 0; row < 8; row++) for (let col = 0; col < 8; col++) {
  const cell = document.createElement("button");
  const move = `${"abcdefgh"[col]}${row + 1}`;
  cell.type = "button";
  cell.className = "cell";
  cell.dataset.move = move;
  cell.setAttribute("aria-label", move);
  cell.disabled = true;
  cell.addEventListener("pointerenter", (event) => {
    if (event.pointerType === "mouse") inspectCandidate(move);
  });
  cell.addEventListener("focus", () => inspectCandidate(move));
  cell.addEventListener("click", () => {
    if (!snapshot || !canMove(snapshot) || !snapshot.legal.includes(move)) return;
    submittingMove = true;
    clearAdvisorDisplay();
    send({ type: "move", sessionId: snapshot.sessionId, revision: snapshot.revision, move });
  });
  cells.push(cell);
  board.append(cell);
}

for (const field of Object.values(fields)) {
  field.querySelector<HTMLSelectElement>("[name=player]")!.addEventListener("change", () => updateSettings(field));
  field.querySelector<HTMLSelectElement>("[name=advisor]")!.addEventListener("change", () => updateSettings(field));
}
startButton.addEventListener("click", () => {
  const black = readSeat(fields.black);
  const white = readSeat(fields.white);
  if (!black || !white) return;
  const seed = (byId("seed") as HTMLInputElement).value.trim();
  if (seed && (!/^(0|[1-9][0-9]*)$/.test(seed) || !Number.isInteger(Number(seed)) || Number(seed) > 0xffffffff)) { showError("Random seed は 0〜4294967295 の整数を入力してください。"); return; }
  const openingChoice = (byId("opening") as HTMLSelectElement).value;
  const opening = openingChoice === "standard" ? { kind: "standard" } :
    openingChoice === "xot-small" ? { kind: "xot", list: "small" } : { kind: "xot" };
  showError("");
  startingGame = true;
  clearAdvisorDisplay();
  send({ type: "start", black, white, opening, ...(seed ? { seed: Number(seed) } : {}) });
});

connect();

function connect() {
  const url = new URL("/ws", location.href);
  url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
  socket = new WebSocket(url);
  connection.textContent = "接続中…";
  socket.addEventListener("open", () => {
    connection.textContent = "接続済み";
    startButton.disabled = players.length === 0;
    const token = localStorage.getItem(tokenKey);
    if (token) send({ type: "resume", token });
  });
  socket.addEventListener("message", (event) => {
    let message: ServerMessage;
    try { message = JSON.parse(event.data) as ServerMessage; } catch { showError("サーバーから不正な応答を受信しました。"); return; }
    if (message.type === "catalog") { players = message.players; renderCatalog(message); }
    else if (message.type === "snapshot") {
      if (message.token) localStorage.setItem(tokenKey, message.token);
      if (message.snapshot.sessionId !== snapshot?.sessionId) startingGame = false;
      if (message.snapshot.revision !== snapshot?.revision || message.snapshot.sessionId !== snapshot?.sessionId || message.snapshot.error) {
        submittingMove = false;
      }
      snapshot = message.snapshot;
      renderSnapshot(message.snapshot);
    } else if (message.type === "error") {
      if (message.request === "start") startingGame = false;
      if (message.request === "resume" || message.replaced) {
        localStorage.removeItem(tokenKey);
        clearGame();
      } else if (message.request === "start" && snapshot) {
        renderSnapshot(snapshot);
      }
      showError(message.error ?? message.message ?? "サーバーエラー");
    }
  });
  socket.addEventListener("close", () => {
    connection.textContent = "切断。再接続中…";
    startButton.disabled = true;
    startingGame = false;
    submittingMove = false;
    clearAdvisorDisplay();
    if (!intentionalClose) reconnectTimer = window.setTimeout(connect, 1000);
  });
  socket.addEventListener("error", () => { connection.textContent = "接続エラー"; });
}

window.addEventListener("beforeunload", () => { intentionalClose = true; if (reconnectTimer) clearTimeout(reconnectTimer); socket?.close(); });

function renderCatalog(message: Extract<ServerMessage, { type: "catalog" }>) {
  for (const field of Object.values(fields)) {
    const select = field.querySelector<HTMLSelectElement>("[name=player]")!;
    const advisor = field.querySelector<HTMLSelectElement>("[name=advisor]")!;
    const previous = select.value;
    const previousAdvisor = advisor.value;
    select.replaceChildren();
    advisor.replaceChildren(new Option("なし", "none"));
    for (const player of message.players) {
      const option = new Option(`${player.label ?? player.id}${player.available === false ? `（利用不可: ${player.reason ?? "未設定"}）` : ""}`, player.id);
      option.disabled = player.available === false;
      select.add(option);
      if (searchingPlayers.includes(player.id)) {
        const advisorOption = new Option(option.text, player.id);
        advisorOption.disabled = option.disabled;
        advisor.add(advisorOption);
      }
    }
    if (players.some((player) => player.id === previous && player.available !== false)) select.value = previous;
    else select.value = players.find((player) => player.id === "human" && player.available !== false)?.id ?? players.find((player) => player.available !== false)?.id ?? "";
    advisor.value = players.some((player) => player.id === previousAdvisor && player.available !== false) ? previousAdvisor : "none";
    for (const name of ["openingDepth", "midgameDepth", "advisorOpeningDepth", "advisorMidgameDepth"]) {
      const input = field.querySelector<HTMLInputElement>(`[name=${name}]`)!;
      const midgame = name === "midgameDepth" || name === "advisorMidgameDepth";
      const range = midgame ? message.limits?.midgameDepth : message.limits?.openingDepth;
      input.min = String(range?.[0] ?? 1); input.max = String(range?.[1] ?? (midgame ? 16 : 12));
    }
    for (const name of ["exact", "advisorExact"]) {
      const input = field.querySelector<HTMLInputElement>(`[name=${name}]`)!;
      input.min = String(message.limits?.exact?.[0] ?? 0); input.max = String(message.limits?.exact?.[1] ?? 30);
    }
    updateSettings(field);
  }
  startButton.disabled = socket?.readyState !== WebSocket.OPEN || !players.some((player) => player.available !== false);
}

function updateSettings(field: HTMLFieldSetElement) {
  const player = field.querySelector<HTMLSelectElement>("[name=player]")!.value;
  const advisor = field.querySelector<HTMLSelectElement>("[name=advisor]")!.value;
  field.querySelector<HTMLElement>(".search-settings")!.hidden = !searchingPlayers.includes(player);
  field.querySelector<HTMLElement>(".advisor-settings")!.hidden = player !== "human";
  field.querySelector<HTMLElement>(".advisor-search-settings")!.hidden = player !== "human" || advisor === "none";
  field.querySelector<HTMLElement>(".search-settings .table32-opening")!.hidden = player !== "table32";
  field.querySelector<HTMLElement>(".advisor-settings .table32-opening")!.hidden = advisor !== "table32";
}

function readSeat(field: HTMLFieldSetElement): Seat | undefined {
  const id = field.querySelector<HTMLSelectElement>("[name=player]")!.value;
  if (!id || players.find((player) => player.id === id)?.available === false) { showError("利用可能な対局者を選んでください。"); return; }
  if (id === "human") {
    const advisorId = field.querySelector<HTMLSelectElement>("[name=advisor]")!.value;
    if (advisorId === "none") return { id, advisor: null };
    if (!searchingPlayers.includes(advisorId) || players.find((player) => player.id === advisorId)?.available !== true) {
      showError("利用可能な Advisor を選んでください。"); return;
    }
    const settings = readSearchSettings(field, advisorId, "advisor");
    return settings ? { id, advisor: settings } : undefined;
  }
  if (!searchingPlayers.includes(id)) return { id };
  return readSearchSettings(field, id, "player");
}

function readSearchSettings(field: HTMLFieldSetElement, id: string, role: "player" | "advisor"): SearchSettings | undefined {
  const names = role === "advisor" ? ["advisorOpeningDepth", "advisorMidgameDepth", "advisorExact"] : ["openingDepth", "midgameDepth", "exact"];
  const inputs = names.map((name) => field.querySelector<HTMLInputElement>(`[name=${name}]`)!);
  const values = inputs.map((input) => Number(input.value));
  if (inputs.some((input, index) => input.value.trim() === "" || !Number.isInteger(values[index]) || values[index] < Number(input.min) || values[index] > Number(input.max))) {
    showError("探索設定が許可範囲外です。"); return;
  }
  const settings: SearchSettings = { id, openingDepth: values[0], midgameDepth: values[1], exact: values[2] };
  if (id === "table32") {
    const mode = role === "advisor" ? "advisorTable32Opening" : "table32Opening";
    settings.table32Opening = field.querySelector<HTMLSelectElement>(`[name=${mode}]`)!.value === "dictionary" ? "dictionary" : "model";
  }
  return settings;
}

function renderSnapshot(state: Snapshot) {
  if (state.board.length !== 64) { clearGame(); showError("盤面データが不正です。"); return; }
  const interactive = canMove(state);
  const turn = normalizeColor(state.turn);
  const strategic = turn !== null && state[turn].advisor?.id === "strategic";
  const scores = interactive ? scoreMap(state) : null;
  const strategicScores = strategic && scores ? strategicScoreDisplay(scores) : null;
  renderBoard(state, interactive, strategic ? null : scores, strategicScores);
  updateAdvisorLegend(strategicScores);
  updateCurrentEvaluation(scores ? state.advisor?.currentValue : undefined);
  updateCandidatePanel(state, strategicScores);
  byId("black-count").textContent = String(state.counts.B);
  byId("white-count").textContent = String(state.counts.W);
  byId("game-opening").textContent = state.opening.kind === "xot"
    ? `XOT（${state.opening.list}） ${state.opening.notation}` : "通常";
  byId("black-seat").textContent = seatLabel(state.black);
  byId("white-seat").textContent = seatLabel(state.white);
  for (const [color, side] of [["black", "B"], ["white", "W"]] as const) {
    byId(`${color}-thinking-time`).textContent = `${(state.thinkingTimeMs[side] / 1000).toFixed(1)} 秒`;
    byId(`${color}-advisor-status`).textContent = !startingGame && !submittingMove && state.advisor?.seat === side && state.advisor.pending ? "Advisor 思考中…" : "";
  }
  byId("advisor-error").textContent = !startingGame && !submittingMove && state.advisor?.error ? `Advisor: ${state.advisor.error}` : "";
  byId("last-move").textContent = state.lastMove ? `${colorLabel(state.lastMove.side)} ${state.lastMove.move}` : "—";
  byId("turn").textContent = state.result ? "対局終了" : `${colorLabel(state.turn)}の手番`;
  byId("activity").textContent = state.lastPass ? `${colorLabel(state.lastPass)}がパスしました。` : state.result ? "" : state.thinking ? `${colorLabel(state.turn)}が思考中…` : interactive ? "緑の候補を選んで着手してください。" : "相手の着手を待っています。";
  byId("result").textContent = state.result === "draw" ? "引き分け" : state.result ? `${colorLabel(state.result)}の勝ち` : "";
  byId("identities").textContent = state.identities ? JSON.stringify(state.identities, null, 2) : "—";
  showError(state.error ?? "");
}

function renderBoard(state: Snapshot, interactive: boolean,
  scores: Map<string, AdvisorScore> | null = null, strategicScores: Map<string, StrategicDisplay> | null = null) {
  const legal = new Set(state.legal);
  cells.forEach((cell, index) => {
    const move = cell.dataset.move!;
    const disc = state.board[index];
    const strategicScore = strategicScores?.get(move);
    const legacyScore = scores?.get(move);
    let description = "空き";
    cell.replaceChildren();
    cell.removeAttribute("title");
    if (disc === "B" || disc === "W") {
      const piece = document.createElement("span");
      piece.className = `piece ${disc === "B" ? "black" : "white"}`;
      cell.append(piece);
      description = colorLabel(disc);
    } else if (legal.has(move)) {
      const hint = document.createElement("span");
      description = "合法手";
      if (strategicScore) {
        const unit = document.createElement("span");
        unit.className = "hint-unit";
        unit.textContent = strategicScore.unit;
        hint.className = "hint-score strategic-score";
        hint.append(unit, strategicScore.value);
        description += ` Advisor ${strategicScore.label}`;
      } else if (legacyScore) {
        hint.className = "hint-score";
        hint.textContent = signedScore(legacyScore.value);
        if (legacyScore.unit) {
          hint.textContent += scoreUnit(legacyScore.unit);
          const label = `${scoreDescription(legacyScore.unit, legacyScore.exact)} ${hint.textContent}`;
          cell.title = label;
          description += ` Advisor ${label}`;
        } else {
          description += ` Advisor ${hint.textContent}`;
        }
      } else {
        hint.className = "hint";
        hint.textContent = "●";
      }
      cell.append(hint);
    }
    cell.classList.toggle("last", move === state.lastMove?.move);
    cell.disabled = !interactive || !legal.has(move);
    cell.setAttribute("aria-label", `${move} ${description}${move === state.lastMove?.move ? " 最後の着手" : ""}`);
  });
}

function clearAdvisorDisplay() {
  if (snapshot) renderBoard(snapshot, false);
  updateAdvisorLegend(null);
  updateCurrentEvaluation();
  updateCandidatePanel();
  for (const id of ["black-advisor-status", "white-advisor-status", "advisor-error"]) byId(id).textContent = "";
}

function clearGame() {
  snapshot = undefined;
  clearAdvisorDisplay();
  for (const cell of cells) {
    cell.replaceChildren();
    cell.classList.remove("last");
    cell.removeAttribute("title");
    cell.disabled = true;
    cell.setAttribute("aria-label", cell.dataset.move!);
  }
  for (const color of ["black", "white"]) {
    byId(`${color}-count`).textContent = "2";
    byId(`${color}-thinking-time`).textContent = "0.0 秒";
    byId(`${color}-seat`).textContent = "—";
  }
  for (const id of ["game-opening", "last-move", "identities"]) byId(id).textContent = "—";
  for (const id of ["activity", "result"]) byId(id).textContent = "";
  byId("turn").textContent = "対局を開始してください";
}

function canMove(state: Snapshot) {
  const turn = normalizeColor(state.turn);
  return socket?.readyState === WebSocket.OPEN && !startingGame && !submittingMove && !state.result && (!state.error || state.recoverable === true) && !state.thinking && turn !== null && state[turn]?.id === "human";
}

function seatLabel(seat: Seat) {
  const name = players.find((player) => player.id === seat.id)?.label ?? seat.id;
  const search = seat.openingDepth !== undefined ? ` · 序盤 ${seat.openingDepth} · 中盤 ${seat.midgameDepth} · 完全読み開始空き数 ${seat.exact}` : "";
  const advisorName = seat.advisor ? players.find((player) => player.id === seat.advisor?.id)?.label ?? seat.advisor.id : null;
  const opening = seat.table32Opening ? ` · ${openingLabels[seat.table32Opening]}` : "";
  const advisorOpening = seat.advisor?.table32Opening ? `・${openingLabels[seat.advisor.table32Opening]}` : "";
  const advisor = seat.advisor ? ` · Advisor ${advisorName}（序盤 ${seat.advisor.openingDepth}・中盤 ${seat.advisor.midgameDepth}・完全読み開始空き数 ${seat.advisor.exact}${advisorOpening}）` : "";
  return `${name}${search}${opening}${advisor}`;
}

function scoreMap(state: Snapshot): Map<string, AdvisorScore> | null {
  const advisor = state.advisor;
  if (!advisor || advisor.pending || advisor.error || !advisor.seat || normalizeColor(advisor.seat) !== normalizeColor(state.turn) || !Array.isArray(advisor.scores)) return null;
  if (advisor.scores.length !== state.legal.length) return null;
  const scores = new Map<string, AdvisorScore>();
  for (const entry of advisor.scores) {
    if (!entry || !state.legal.includes(entry.move) || !Number.isFinite(entry.value) || scores.has(entry.move)) return null;
    scores.set(entry.move, entry);
  }
  return scores;
}

function strategicScoreDisplay(scores: Map<string, AdvisorScore>): Map<string, StrategicDisplay> | null {
  if (!scores.size) return null;
  let bestHeuristic = -Infinity;
  for (const score of scores.values()) {
    if (typeof score.exact !== "boolean" || !Number.isInteger(score.value) || !score.observation) return null;
    if (!score.exact) bestHeuristic = Math.max(bestHeuristic, score.value);
  }
  const display = new Map<string, StrategicDisplay>();
  for (const [move, score] of scores) {
    const value = score.exact
      ? (score.value > 0 ? `+${score.value}` : String(score.value))
      : String(score.value - bestHeuristic);
    const unit = score.exact ? "石" : "差";
    const label = score.exact ? `完全読みの石差 ${value}石` : `探索候補内の最高評価との差 ${value} 評価点`;
    display.set(move, { value, unit, label, observation: score.observation! });
  }
  return display;
}

function updateAdvisorLegend(scores: Map<string, StrategicDisplay> | null) {
  const units = new Set(Array.from(scores?.values() ?? [], (score) => score.unit));
  byId("advisor-legend").hidden = units.size === 0;
  byId("heuristic-legend").hidden = !units.has("差");
  byId("exact-legend").hidden = !units.has("石");
}

function updateCandidatePanel(state?: Snapshot, scores: Map<string, StrategicDisplay> | null = null) {
  candidateScores = scores;
  const position = state && candidateScores ? `${state.sessionId}:${state.revision}:${state.turn}` : undefined;
  byId("candidate-panel").hidden = position === undefined;
  if (candidatePosition === position) {
    if (inspectedMove) inspectCandidate(inspectedMove);
    return;
  }

  candidatePosition = position;
  const buttons = byId("candidate-buttons");
  buttons.replaceChildren();
  for (const move of candidateScores?.keys() ?? []) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = move;
    button.dataset.move = move;
    button.setAttribute("aria-pressed", "false");
    button.addEventListener("click", () => inspectCandidate(move));
    buttons.append(button);
  }
  inspectCandidate();
}

function inspectCandidate(move?: string) {
  const score = move ? candidateScores?.get(move) : undefined;
  if (move && !score) return;
  const observation = score?.observation;
  inspectedMove = move;
  for (const button of byId("candidate-buttons").querySelectorAll("button")) {
    button.setAttribute("aria-pressed", String(button.dataset.move === move));
  }
  byId("candidate-coordinate").textContent = score ? `${move} の解説` : candidateScores ? "解説を読む候補手を選んでください。" : "";
  byId("candidate-search").textContent = score ? `探索結果 — ${score.label}` : "";
  byId("candidate-observation-heading").textContent = observation ? "着手直後の観測" : "";
  byId("candidate-observations").hidden = !observation;
  const next = observation?.next;
  const outcome = next === "opponent_pass" ? "（相手はパス）" : next === "game_over" ? "（終局）" : "";
  byId("candidate-replies").textContent = observation ? `${observation.opponent_legal_moves} 手${outcome}` : "";
  byId("candidate-flips").textContent = observation ? `${observation.flipped_discs} 石` : "";
  byId("candidate-openness").textContent = observation ? String(observation.openness) : "";
  byId("candidate-corners").textContent = observation?.opponent_corners.length
    ? `相手がすぐ取れる隅 ${observation.opponent_corners.join("、")}` : "";
}

function scoreUnit(unit: ScoreUnit) {
  return unit === "disc_margin" ? "石" : "点";
}

function scoreDescription(unit: ScoreUnit, exact?: boolean) {
  return unit === "disc_margin" ? exact ? "確定石差" : "推定石差" : "評価点";
}

function updateCurrentEvaluation(score?: AdvisorState["currentValue"]) {
  const output = byId("current-evaluation");
  output.hidden = !score;
  output.textContent = score
    ? `現在の評価（手番側の${scoreDescription(score.unit, score.exact)}） ${signedScore(score.value)}${scoreUnit(score.unit)}`
    : "";
}

function signedScore(value: number): string {
  const rounded = Math.sign(value) * Math.round(Math.abs(value));
  return rounded < 0 ? String(rounded) : `+${rounded}`;
}

function normalizeColor(value: Snapshot["turn"] | string | null | undefined): Color | null {
  return value === "black" || value === "B" ? "black" : value === "white" || value === "W" ? "white" : null;
}

function colorLabel(value: Snapshot["turn"] | string | null | undefined) { const color = normalizeColor(value); return color === "black" ? "黒" : color === "white" ? "白" : "次"; }
function showError(value: string) { byId("error").textContent = value; }
function send(value: object) { if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify(value)); }
function byId(id: string) { return document.getElementById(id)!; }
