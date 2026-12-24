import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdtempSync, writeFileSync, chmodSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { Session, catalog, oracleDepthArgs, verifyConfig } from './session.mjs';
import { INITIAL_BOARD, legalMoves } from './rules.mjs';

const config = { cli: '/unused', cliSha256: 'fixed', repoRoot: '/tmp', trained: null, oracle: null };
const strategic = { id: 'strategic', openingDepth: 2, midgameDepth: 4, exact: 16 };
const human = { id: 'human' };
const oracle = { ...strategic, id: 'oracle' };
const startingObservation = { opponent_legal_moves: 3, opponent_corners: [], flipped_discs: 1, openness: 4, next: 'opponent_move' };
const xotPosition = {
  notation: 'd3e3f2e2f1g1h1c2',
  board: '.....BBB..W.BW.....WW......BW......BW...........................',
  turn: 'B'
};
function deferred() {
  let resolve;
  const promise = new Promise(complete => { resolve = complete; });
  return { promise, resolve };
}

function xotFixture(t, script) {
  const directory = mkdtempSync(join(tmpdir(), 'reversi-xot-session-'));
  t.after(() => rmSync(directory, { recursive: true, force: true }));
  const cli = join(directory, 'cli');
  writeFileSync(cli, `#!${process.execPath}\n${script}\n`, { mode: 0o755 });
  return { ...config, cli, repoRoot: directory, oracle: { binary: '/unused', dataDir: directory } };
}

function game(black = { id: 'human' }, white = { id: 'human' }, now) {
  const messages = [];
  const session = new Session({ black, white, seed: 42 }, config, message => messages.push(message), now);
  return { session, messages };
}

test('opening settings default to standard and reject invalid kinds, objects and lists', () => {
  const { session } = game();
  assert.deepEqual(session.snapshot().opening, { kind: 'standard' });
  assert.equal(session.snapshot().revision, 0);
  assert.equal(session.snapshot().lastMove, null);
  for (const opening of [null, [], 'xot', {}, { kind: 'other' }, { kind: 'xot', list: null },
    { kind: 'xot', list: 'medium' }, { kind: 'standard', list: 'large' }]) {
    assert.throws(() => new Session({ black: human, white: human, opening }, config, () => {}), /invalid opening/);
  }
});

test('XOT waits for all eight plays on both Oracle seats before committing the position', async t => {
  const local = xotFixture(t, `
    if (process.argv.slice(2).join(' ') !== '--xot-opening large') process.exit(2);
    console.log(JSON.stringify(${JSON.stringify(xotPosition)}));
  `);
  let clock = 0;
  const messages = [];
  const session = new Session({ black: oracle, white: oracle, opening: { kind: 'xot' }, seed: 4 }, local,
    message => messages.push(message), () => clock);
  t.after(() => session.close());
  const expected = xotPosition.notation.match(/../g).map((move, i) => `play ${i % 2 ? 'white' : 'black'} ${move}`);
  const commands = { B: [], W: [] };
  const finalWhitePlay = deferred();
  const whiteIsWaiting = deferred();
  for (const side of ['B', 'W']) {
    session.processes[side] = { gtp: async command => {
      commands[side].push(command);
      clock += 50;
      if (side === 'W' && commands.W.length === 8) {
        whiteIsWaiting.resolve();
        await finalWhitePlay.promise;
      }
      return ['='];
    }, close() {} };
  }
  const initializing = session.initializeOpening();
  await Promise.race([whiteIsWaiting.promise, initializing]);
  assert.equal(session.board, INITIAL_BOARD);
  assert.equal(session.revision, 0);
  assert.deepEqual(messages, []);
  finalWhitePlay.resolve();
  await initializing;
  assert.deepEqual(commands, { B: expected, W: expected });
  session.publish(true);
  const { snapshot } = messages.at(-1);
  assert.deepEqual(snapshot.opening, { kind: 'xot', list: 'large', notation: xotPosition.notation });
  assert.equal(snapshot.board, xotPosition.board);
  assert.equal(snapshot.turn, 'B');
  assert.equal(snapshot.revision, 8);
  assert.deepEqual(snapshot.lastMove, { side: 'W', move: 'c2' });
  assert.equal(snapshot.lastPass, null);
  assert.deepEqual(snapshot.thinkingTimeMs, { B: 0, W: 0 });
  assert.equal(snapshot.seed, 4);

  const blackMove = legalMoves(snapshot.board, 'B')[0];
  session.processes.B.gtp = async command => {
    assert.equal(command, 'genmove black');
    clock += 7;
    return [`= ${blackMove}`];
  };
  session.processes.W.gtp = async command => {
    commands.W.push(command);
    if (command.startsWith('play ')) return ['='];
    assert.equal(command, 'genmove white');
    session.close();
    return ['= pass'];
  };
  await session.drive();
  assert.equal(session.revision, 9);
  assert.deepEqual(commands.W.slice(8), [`play black ${blackMove}`, 'genmove white']);
  assert.deepEqual(session.thinkingTimeMs, { B: 7, W: 0 });
});

test('XOT uses the selected list and passes the replayed position to the first project AI and Advisor queries', async t => {
  const local = xotFixture(t, `
    if (process.argv.slice(2).join(' ') !== '--xot-opening small') process.exit(2);
    console.log(JSON.stringify(${JSON.stringify(xotPosition)}));
  `);
  const opening = { kind: 'xot', list: 'small' };
  const ai = new Session({ black: strategic, white: human, opening }, local, () => {});
  const advisor = new Session({ black: { ...human, advisor: { ...strategic, id: 'novice' } }, white: human, opening }, local, () => {});
  t.after(() => { ai.close(); advisor.close(); });
  const legal = legalMoves(xotPosition.board, 'B');
  const received = [];
  ai.processes.B = { command: async query => {
    received.push(query);
    return `${ai.sessionId}:8\t${legal[0]}`;
  }, close() {} };
  advisor.advisorConfigIds.B = 'project-ai-advisor-v2:0123456789abcdef';
  advisor.advisorProcesses.B = { command: async query => {
    received.push(query);
    return JSON.stringify({ schema_version: 2, score_contract: 'winner-empty-v1', position_id: `${advisor.sessionId}:8:advisor`,
      board: xotPosition.board, side: 'B', config_id: advisor.advisorConfigIds.B, outcome: 'move', completed_depth: 2, exact: false,
      scores: legal.map(move => ({ move, value: 0, completed_depth: 2, exact: false })) });
  }, close() {} };
  await ai.initializeOpening();
  await ai.drive();
  await advisor.initializeOpening();
  advisor.beginAdvisor();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(received, [`${ai.sessionId}:8\t${xotPosition.board}\tB`, `${advisor.sessionId}:8:advisor\t${xotPosition.board}\tB`]);
  assert.equal(ai.revision, 9);
  assert.equal(advisor.revision, 8);
  assert.deepEqual(advisor.snapshot().advisor.scores, legal.map(move => ({ move, value: 0 })));
  assert.deepEqual(advisor.snapshot().opening, { ...opening, notation: xotPosition.notation });
});

test('XOT failures and cancellation leave the initial board and publish no snapshots', async t => {
  const local = xotFixture(t, `console.log(JSON.stringify(${JSON.stringify(xotPosition)}));`);
  const messages = [];
  const session = new Session({ black: oracle, white: human, opening: { kind: 'xot' } }, local, message => messages.push(message));
  t.after(() => session.close());
  session.processes.B = { gtp: async () => { throw new Error('Oracle rejected opening'); }, close() {} };
  await assert.rejects(session.initializeOpening(), /XOT initialization failed: Oracle rejected opening/);
  assert.equal(session.board, INITIAL_BOARD);
  assert.equal(session.revision, 0);
  assert.deepEqual(messages, []);

  const playStarted = deferred();
  const playResponse = deferred();
  const calls = [];
  session.processes.B = { gtp: async command => {
    calls.push(command);
    playStarted.resolve();
    return playResponse.promise;
  }, close() {} };
  const initializing = session.initializeOpening();
  await Promise.race([playStarted.promise, initializing]);
  session.close();
  playResponse.resolve(['=']);
  await initializing;
  assert.deepEqual(calls, ['play black d3']);
  assert.equal(session.revision, 0);
  assert.deepEqual(messages, []);
});

test('human move advances revision and stale or illegal move leaves board unchanged', async () => {
  const { session, messages } = game();
  await session.humanMove({ sessionId: session.sessionId, revision: 0, move: 'd3' });
  assert.equal(session.revision, 1);
  assert.equal(session.turn, 'W');
  const board = session.board;
  await session.humanMove({ sessionId: session.sessionId, revision: 0, move: 'c3' });
  assert.equal(session.board, board);
  assert.equal(session.revision, 1);
  assert.match(messages.at(-1).snapshot.error, /stale/);
  assert.equal(session.error, null);
});

test('both random seats finish from a fixed seed', async () => {
  const first = game({ id: 'random' }, { id: 'random' });
  const second = game({ id: 'random' }, { id: 'random' });
  await first.session.drive(); await second.session.drive();
  assert.equal(first.session.revision, second.session.revision);
  assert.equal(first.session.board, second.session.board);
  assert.ok(first.session.result);
  assert.equal(first.session.board.includes('.'), false);
});

test('invalid AI answer reports error without advancing position', async () => {
  const { session } = game(strategic);
  session.query = async () => 'pass';
  await session.drive();
  assert.equal(session.revision, 0);
  assert.equal(session.board[27], 'W');
  assert.match(session.error, /invalid pass/);
});

test('stale AI response and oracle invalid pass cannot advance the board', async () => {
  const ai = game({ id: 'novice', openingDepth: 2, midgameDepth: 2, exact: 0 }).session;
  ai.query = async () => { ai.revision++; return 'd3'; };
  await ai.drive();
  assert.match(ai.error, /late AI response/);
  assert.equal(ai.board[19], '.');
  const oracleConfig = { ...config, oracle: { binary: '/unused-oracle', sha256: 'fixed', dataDir: '/tmp' } };
  const oracle = new Session({ black: { id: 'oracle', openingDepth: 2, midgameDepth: 4, exact: 0 }, white: { id: 'human' } }, oracleConfig, () => {});
  oracle.processes.B = { gtp: async () => ['= pass'], close() {} };
  await oracle.drive();
  assert.match(oracle.error, /invalid pass/);
  assert.equal(oracle.revision, 0);
});

test('unavailable seats and settings beyond accepted range are rejected', () => {
  assert.throws(() => game({ id: 'trained-baseline' }), /unavailable/);
  assert.throws(() => game({ ...strategic, openingDepth: 13 }), /outside accepted/);
  assert.throws(() => game({ ...strategic, exact: 31 }), /outside accepted/);
  const legacy = game({ id: 'strategic', depth: 4, exact: 12 }).session.black;
  assert.deepEqual(legacy, { id: 'strategic', openingDepth: 4, midgameDepth: 4, exact: 12 });
});

test('Oracle move phases and exact threshold use decision numbers', () => {
  assert.deepEqual(oracleDepthArgs({ openingDepth: 2, midgameDepth: 4, exact: 0 }),
    ['-depthprobrange', '1', '20', '2', '100', '-depthprobrange', '21', '60', '4', '100']);
  const exact = oracleDepthArgs({ openingDepth: 2, midgameDepth: 4, exact: 16 });
  assert.deepEqual(exact.slice(0, 10), ['-depthprobrange', '1', '20', '2', '100', '-depthprobrange', '21', '44', '4', '100']);
  assert.deepEqual(exact.slice(10, 15), ['-depthprobrange', '45', '45', '16', '100']);
});

test('Advisor publishes only a complete current-position score set and never blocks a human move', async () => {
  const { session, messages } = game({ id: 'human', advisor: strategic });
  let answer;
  let closed = false;
  session.advisorProcesses.B = { command: () => new Promise(resolve => { answer = resolve; }), close: () => { closed = true; } };
  session.beginAdvisor();
  assert.equal(session.snapshot().advisor.pending, true);
  assert.equal(session.snapshot().advisor.scores, null);
  await session.humanMove({ sessionId: session.sessionId, revision: 0, move: 'd3' });
  assert.equal(closed, true);
  answer(JSON.stringify({ schema_version: 2, score_contract: 'winner-empty-v1', position_id: `${session.sessionId}:0:advisor`, board: session.board,
    side: 'B', config_id: 'wrong', outcome: 'move', completed_depth: 1, exact: false, scores: [] }));
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(session.snapshot().advisor, null);
  assert.equal(session.revision, 1);
  assert.ok(messages.some(message => message.snapshot?.advisor?.pending));
});

test('Advisor rejects incomplete and non-finite results without stopping play', async () => {
  const { session } = game({ id: 'human', advisor: strategic });
  session.advisorProcesses.B = { command: async () => JSON.stringify({ schema_version: 2, score_contract: 'winner-empty-v1',
    position_id: `${session.sessionId}:0:advisor`, board: session.board, side: 'B',
    config_id: 'wrong', outcome: 'move', completed_depth: 1, exact: false,
    scores: [{ move: 'd3', value: Infinity, completed_depth: 1, exact: false }] }), close() {} };
  session.beginAdvisor();
  await new Promise(resolve => setImmediate(resolve));
  assert.match(session.advisor.error, /invalid Advisor/);
  assert.equal(session.error, null);
  await session.humanMove({ sessionId: session.sessionId, revision: 0, move: 'd3' });
  assert.equal(session.revision, 1);
});

test('Advisor atomically accepts the exact legal set and reconnect snapshot retains it', async () => {
  const { session, messages } = game({ id: 'human', advisor: strategic });
  session.advisorConfigIds.B = 'project-ai-advisor-v2:0123456789abcdef';
  const scores = session.snapshot().legal.map((move, index) => ({
    move, value: index - 1.5, completed_depth: 2, exact: false, observation: startingObservation
  }));
  session.advisorProcesses.B = { command: async () => JSON.stringify({ schema_version: 2, score_contract: 'winner-empty-v1',
    position_id: `${session.sessionId}:0:advisor`, board: session.board, side: 'B',
    config_id: session.advisorConfigIds.B, outcome: 'move', completed_depth: 2, exact: false, scores }), close() {} };
  session.beginAdvisor();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(session.advisor.pending, false);
  assert.deepEqual(session.snapshot().advisor.scores.map(({ move }) => move), session.snapshot().legal);
  assert.deepEqual(session.snapshot().advisor.scores[0].observation, startingObservation);
  assert.equal(messages.filter(message => message.snapshot?.advisor?.scores).length, 1);
  session.publish(true);
  assert.deepEqual(messages.at(-1).snapshot.advisor, session.advisor);
});

test('Strategic Advisor rejects malformed, missing, or mismatched observations atomically', async () => {
  for (const observation of [undefined, { ...startingObservation, openness: 8 },
    { ...startingObservation, flipped_discs: 0 }, { ...startingObservation, opponent_legal_moves: 4 },
    { ...startingObservation, opponent_corners: ['a1'] }, { ...startingObservation, next: 'opponent_pass' }]) {
    const { session } = game({ id: 'human', advisor: strategic });
    session.advisorConfigIds.B = 'project-ai-advisor-v2:0123456789abcdef';
    const scores = session.snapshot().legal.map((move, index) => ({
      move, value: 0, completed_depth: 2, exact: false, observation: index ? startingObservation : observation
    }));
    session.advisorProcesses.B = { command: async () => JSON.stringify({ schema_version: 2, score_contract: 'winner-empty-v1',
      position_id: `${session.sessionId}:0:advisor`, board: session.board, side: 'B',
      config_id: session.advisorConfigIds.B, outcome: 'move', completed_depth: 2, exact: false, scores }), close() {} };
    session.beginAdvisor();
    await new Promise(resolve => setImmediate(resolve));
    assert.match(session.advisor.error, /invalid Strategic Advisor observation/);
    assert.equal(session.advisor.scores, null);
    assert.equal(session.revision, 0);
    assert.equal(session.error, null);
  }
});

test('Strategic Advisor preserves exactness and observations for a mixed White candidate set', async () => {
  const { session } = game(human, { ...human, advisor: strategic });
  session.board = '.BW.....WB........W.............................................';
  session.turn = 'W';
  session.advisorConfigIds.W = 'project-ai-advisor-v2:0123456789abcdef';
  const expected = [
    { move: 'a1', value: 64, exact: true, observation: { opponent_legal_moves: 0, opponent_corners: [], flipped_discs: 2, openness: 4, next: 'game_over' } },
    { move: 'c2', value: -85, exact: false, observation: { opponent_legal_moves: 3, opponent_corners: [], flipped_discs: 1, openness: 3, next: 'opponent_move' } },
    { move: 'a3', value: -50, exact: false, observation: { opponent_legal_moves: 2, opponent_corners: [], flipped_discs: 1, openness: 3, next: 'opponent_move' } },
  ];
  session.advisorProcesses.W = { command: async () => JSON.stringify({ schema_version: 2, score_contract: 'winner-empty-v1',
    position_id: `${session.sessionId}:0:advisor`, board: session.board, side: 'W',
    config_id: session.advisorConfigIds.W, outcome: 'move', completed_depth: 2, exact: false,
    scores: expected.map(score => ({ ...score, completed_depth: score.exact ? 1 : 2 })) }), close() {} };
  session.beginAdvisor();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(session.snapshot().advisor.scores, expected);
});

test('Advisor rejects old schema and missing or mixed score contracts', async () => {
  for (const [schema_version, score_contract] of [[1, 'winner-empty-v1'], [2, undefined], [2, 'raw-disc-difference-v1']]) {
    const { session } = game({ id: 'human', advisor: strategic });
    session.advisorConfigIds.B = 'project-ai-advisor-v2:0123456789abcdef';
    const scores = session.snapshot().legal.map(move => ({ move, value: 0, completed_depth: 2, exact: false }));
    session.advisorProcesses.B = { command: async () => JSON.stringify({ schema_version, score_contract,
      position_id: `${session.sessionId}:0:advisor`, board: session.board, side: 'B',
      config_id: session.advisorConfigIds.B, outcome: 'move', completed_depth: 2, exact: false, scores }), close() {} };
    session.beginAdvisor();
    await new Promise(resolve => setImmediate(resolve));
    assert.match(session.advisor.error, /invalid Advisor response/);
    assert.equal(session.error, null);
    assert.equal(session.revision, 0);
  }
});

test('Advisor rejects a repeated move even with the right number of scores', async () => {
  const { session } = game({ id: 'human', advisor: strategic });
  session.advisorConfigIds.B = 'project-ai-advisor-v2:0123456789abcdef';
  const scores = session.snapshot().legal.map(() => ({ move: 'd3', value: 0, completed_depth: 2, exact: false, observation: startingObservation }));
  session.advisorProcesses.B = { command: async () => JSON.stringify({ schema_version: 2, score_contract: 'winner-empty-v1',
    position_id: `${session.sessionId}:0:advisor`, board: session.board, side: 'B',
    config_id: session.advisorConfigIds.B, outcome: 'move', completed_depth: 2, exact: false, scores }), close() {} };
  session.beginAdvisor();
  await new Promise(resolve => setImmediate(resolve));
  assert.match(session.advisor.error, /invalid Advisor score/);
});

test('Advisor process startup failure reports an error without stopping the game', async () => {
  const { session } = game({ id: 'human', advisor: strategic });
  session.startAdvisorProcess = () => { throw new Error('advisor executable failed'); };
  session.beginAdvisor();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(session.advisor.pending, false);
  assert.match(session.advisor.error, /advisor executable failed/);
  assert.equal(session.error, null);
  await session.humanMove({ sessionId: session.sessionId, revision: 0, move: 'd3' });
  assert.equal(session.revision, 1);
});

test('Human move cancels an asynchronous Advisor startup without blocking play', async () => {
  const { session } = game({ id: 'human', advisor: strategic });
  let aborted = false;
  session.startAdvisorProcess = () => new Promise((resolve, reject) => {
    const controller = new AbortController();
    session.advisorStarts.B = controller;
    controller.signal.addEventListener('abort', () => { aborted = true; reject(new Error('aborted')); });
  });
  session.beginAdvisor();
  await session.humanMove({ sessionId: session.sessionId, revision: 0, move: 'd3' });
  assert.equal(session.revision, 1);
  assert.equal(aborted, true);
  assert.equal(session.advisor, null);
});

test('Oracle Advisor refuses a binary changed after configuration verification', async () => {
  const directory = mkdtempSync(join(tmpdir(), 'reversi-oracle-advisor-'));
  try {
    const binary = join(directory, 'oracle');
    writeFileSync(binary, 'changed');
    const oracleConfig = { ...config, oracle: { binary, sha256: 'old-digest', dataDir: directory } };
    const session = new Session({ black: { id: 'human', advisor: { id: 'oracle', openingDepth: 1, midgameDepth: 1, exact: 0 } },
      white: { id: 'human' } }, oracleConfig, () => {});
    session.beginAdvisor();
    await new Promise(resolve => setImmediate(resolve));
    assert.match(session.advisor.error, /oracle binary digest changed/);
    assert.equal(session.error, null);
  } finally { rmSync(directory, { recursive: true, force: true }); }
});

test('catalog and both player roles accept the same search boundaries without rounding', () => {
  assert.deepEqual(catalog(config).limits, { openingDepth: [1, 12], midgameDepth: [1, 16], exact: [0, 30] });
  for (const settings of [{ ...strategic, openingDepth: 1, midgameDepth: 1, exact: 0 },
    { ...strategic, openingDepth: 12, midgameDepth: 16, exact: 30 }]) {
    assert.deepEqual(game(settings).session.black, settings);
    assert.deepEqual(game({ id: 'human', advisor: settings }).session.black.advisor, settings);
  }
  for (const [field, invalid] of [['openingDepth', [0, 13, 1.5]], ['midgameDepth', [0, 17, 1.5]], ['exact', [-1, 31, 1.5]]]) {
    for (const value of invalid) {
      const settings = { ...strategic, [field]: value };
      assert.throws(() => game(settings), /outside accepted/);
      assert.throws(() => game({ id: 'human', advisor: settings }), /outside accepted/);
    }
  }
  for (const depth of [1, 12]) {
    const legacy = { id: 'strategic', depth, exact: 30 };
    const expected = { id: 'strategic', openingDepth: depth, midgameDepth: depth, exact: 30 };
    assert.deepEqual(game(legacy).session.black, expected);
    assert.deepEqual(game({ id: 'human', advisor: legacy }).session.black.advisor, expected);
  }
  for (const depth of [0, 13, 16]) {
    const legacy = { id: 'strategic', depth, exact: 0 };
    assert.throws(() => game(legacy), /outside accepted/);
    assert.throws(() => game({ id: 'human', advisor: legacy }), /outside accepted/);
  }
});

test('maximum settings reach match CLI and Advisor CLI and Oracle process arguments', async () => {
  const directory = mkdtempSync(join(tmpdir(), 'reversi-search-settings-'));
  const sessions = [];
  try {
    const cli = join(directory, 'cli');
    writeFileSync(cli, `#!${process.execPath}\nif (process.argv.includes('--print-advisor-config-id')) console.log('project-ai-advisor-v2:0123456789abcdef'); else process.stdin.resume();\n`);
    chmodSync(cli, 0o755);
    const local = verifyConfig({ repoRoot: directory, cli, trained: null, oracle: null });
    const settings = { id: 'strategic', openingDepth: 12, midgameDepth: 16, exact: 30 };
    const expected = ['--opening-depth', '12', '--midgame-depth', '16', '--exact-solver-empty-squares', '30'];
    const match = new Session({ black: settings, white: { id: 'human' } }, local, () => {});
    sessions.push(match); match.open();
    assert.deepEqual(match.snapshot().thinkingTimeMs, { B: 0, W: 0 });
    assert.deepEqual(match.processes.B.child.spawnargs.slice(3, 9), expected);
    const advisor = new Session({ black: { id: 'human', advisor: settings }, white: { id: 'human' } }, local, () => {});
    sessions.push(advisor);
    await advisor.startAdvisorProcess('B');
    assert.deepEqual(advisor.advisorProcesses.B.child.spawnargs.slice(4, 10), expected);
    const oracleConfig = verifyConfig({ ...local, oracle: { binary: cli, dataDir: directory } });
    const oracle = new Session({ black: { ...settings, id: 'oracle' }, white: { id: 'human' } }, oracleConfig, () => {});
    sessions.push(oracle); oracle.open();
    assert.deepEqual(oracle.processes.B.child.spawnargs.slice(6, -2), oracleDepthArgs(settings));
    const oracleAdvisor = new Session({ black: { id: 'human', advisor: { ...settings, id: 'oracle' } }, white: { id: 'human' } }, oracleConfig, () => {});
    sessions.push(oracleAdvisor); await oracleAdvisor.startAdvisorProcess('B');
    assert.deepEqual(oracleAdvisor.advisorProcesses.B.child.spawnargs.slice(3, 9), expected);
    assert.deepEqual(oracleDepthArgs(settings).slice(0, 15),
      ['-depthprobrange', '1', '20', '12', '100', '-depthprobrange', '21', '30', '16', '100', '-depthprobrange', '31', '31', '30', '100']);
  } finally {
    for (const session of sessions) session.close();
    rmSync(directory, { recursive: true, force: true });
  }
});

test('query time accumulates separately for both colors through termination and snapshot republication', async () => {
  let clock = 100;
  const { session, messages } = game({ id: 'random' }, { id: 'random' }, () => clock);
  const initial = session.snapshot();
  const expected = { B: 0, W: 0 };
  const query = session.query.bind(session);
  session.query = async (...args) => {
    const duration = args[0] === 'B' ? 2.5 : 4.25;
    clock += duration; expected[args[0]] += duration;
    return query(...args);
  };
  await session.drive();
  assert.ok(session.result);
  assert.ok(expected.B > 2.5 && expected.W > 4.25);
  assert.deepEqual(session.snapshot().thinkingTimeMs, expected);
  assert.deepEqual(initial.thinkingTimeMs, { B: 0, W: 0 });
  session.publish(true);
  assert.deepEqual(messages.at(-1).snapshot.thinkingTimeMs, expected);
  assert.equal(messages.at(-1).token, session.token);
  assert.deepEqual(game().session.snapshot().thinkingTimeMs, { B: 0, W: 0 });
});

test('query failures and timeouts add elapsed time once before publishing the error', async () => {
  for (const failure of ['query failed', 'process response timed out']) {
    let clock = 10;
    const { session, messages } = game(strategic, { id: 'human' }, () => clock);
    session.query = async () => { clock += 37; throw new Error(failure); };
    await session.drive();
    assert.equal(session.error, failure);
    assert.deepEqual(messages.at(-1).snapshot.thinkingTimeMs, { B: 37, W: 0 });
    await session.drive(); session.publish();
    assert.deepEqual(session.snapshot().thinkingTimeMs, { B: 37, W: 0 });
  }
});

test('forced pass never requests or times the passed color', async () => {
  let clock = 0;
  const { session } = game({ id: 'random' }, { id: 'random' }, () => clock);
  session.board = 'B'.repeat(62) + 'W.';
  const queried = [];
  session.query = async side => { queried.push(side); clock += 8; return 'h8'; };
  await session.drive();
  assert.deepEqual(queried, ['B']);
  assert.equal(session.lastPass, 'W');
  assert.equal(session.result, 'B');
  assert.deepEqual(session.snapshot().thinkingTimeMs, { B: 8, W: 0 });
});

test('Human waiting and completed Advisor analysis are excluded from thinking totals', async () => {
  let clock = 0;
  const { session } = game({ id: 'human', advisor: strategic }, { id: 'human' }, () => clock);
  session.advisorConfigIds.B = 'project-ai-advisor-v2:0123456789abcdef';
  session.advisorProcesses.B = { command: async () => {
    clock += 100;
    return JSON.stringify({ schema_version: 2, score_contract: 'winner-empty-v1', position_id: `${session.sessionId}:0:advisor`, board: session.board,
      side: 'B', config_id: session.advisorConfigIds.B, outcome: 'move', completed_depth: 2, exact: false,
      scores: legalMoves(session.board, 'B').map(move => ({
        move, value: 0, completed_depth: 2, exact: false, observation: startingObservation
      })) });
  }, close() {} };
  session.beginAdvisor();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(session.advisor.pending, false);
  assert.equal(session.advisor.error, null);
  assert.equal(session.advisor.scores.length, 4);
  clock += 1000;
  await session.humanMove({ sessionId: session.sessionId, revision: 0, move: 'd3' });
  assert.deepEqual(session.snapshot().thinkingTimeMs, { B: 0, W: 0 });
});

test('Oracle opponent synchronization is excluded from the next color query time', async () => {
  let clock = 0;
  const local = { ...config, oracle: { binary: '/unused-oracle', sha256: 'fixed', dataDir: '/tmp' } };
  const session = new Session({ black: { id: 'human' }, white: { id: 'oracle', openingDepth: 1, midgameDepth: 1, exact: 0 } }, local, () => {}, () => clock);
  session.processes.W = { gtp: async input => {
    if (input.startsWith('play ')) { clock += 500; return ['=']; }
    clock += 7;
    return [`= ${legalMoves(session.board, 'W')[0]}`];
  }, close() {} };
  await session.humanMove({ sessionId: session.sessionId, revision: 0, move: 'd3' });
  while (session.busy) await new Promise(resolve => setImmediate(resolve));
  assert.equal(session.revision, 2);
  assert.deepEqual(session.snapshot().thinkingTimeMs, { B: 0, W: 7 });
});

test('a closed session late query completion cannot affect a replacement or publish', async () => {
  let clock = 0;
  const old = game(strategic, { id: 'human' }, () => clock);
  let finish;
  old.session.query = () => new Promise(resolve => { finish = resolve; });
  const pending = old.session.drive();
  const messageCount = old.messages.length;
  old.session.close();
  const replacement = game({ id: 'human' }, { id: 'human' }, () => clock);
  clock += 55; finish('d3'); await pending;
  assert.equal(old.session.revision, 0);
  assert.equal(old.messages.length, messageCount);
  assert.deepEqual(replacement.session.snapshot().thinkingTimeMs, { B: 0, W: 0 });
});

const table32Settings = { ...strategic, id: 'table32' };

test('startup registers table32 only after validating artifacts and both opening modes', t => {
  const local = xotFixture(t, `
    const args = process.argv.slice(2);
    const flag = key => args[args.indexOf(key) + 1];
    if (!args.includes('--advisor-analysis') || !args.includes('--print-advisor-config-id') ||
        flag('--evaluator') !== 'trained-table32-partial' ||
        !flag('--trained-artifact').endsWith('/partial.json') ||
        !flag('--fallback-artifact').endsWith('/fallback.json') ||
        !['model', 'dictionary'].includes(flag('--table32-opening'))) process.exit(2);
    console.log('project-ai-advisor-v2:0123456789abcdef');
  `);
  const artifact = join(local.repoRoot, 'partial.json');
  const fallbackArtifact = join(local.repoRoot, 'fallback.json');
  const partial = JSON.stringify({ phases: [15] });
  const fallback = JSON.stringify({ evaluator: 'trained' });
  writeFileSync(artifact, partial);
  writeFileSync(fallbackArtifact, fallback);
  const sha256 = createHash('sha256').update(partial).digest('hex');
  const fallbackSha256 = createHash('sha256').update(fallback).digest('hex');
  const setup = { cli: local.cli, repoRoot: local.repoRoot, table32: { artifact, sha256, fallbackArtifact, fallbackSha256 } };
  const table32 = config => catalog(config).players.find(player => player.id === 'table32');
  assert.equal(table32(verifyConfig({ cli: local.cli })).available, false);
  assert.deepEqual(table32(verifyConfig(setup)), { id: 'table32', label: 'table32', available: true, reason: null });
  assert.throws(() => verifyConfig({ ...setup, table32: { ...setup.table32, sha256: '0'.repeat(64) } }), /artifact digest mismatch/);
  assert.throws(() => verifyConfig({ ...setup, table32: { ...setup.table32, fallbackSha256: undefined } }), /fallback artifact digest mismatch/);
  assert.throws(() => verifyConfig({ ...setup, table32: { artifact, sha256 } }), /model failed CLI validation/);

  const white = { ...human, advisor: { ...table32Settings, table32Opening: 'dictionary' } };
  const session = new Session({ black: table32Settings, white }, setup, () => {});
  assert.equal(session.snapshot().black.table32Opening, 'model');
  assert.equal(session.snapshot().white.advisor.table32Opening, 'dictionary');
  assert.throws(() => new Session({ black: { ...table32Settings, table32Opening: 'other' }, white }, setup, () => {}), /invalid table32 opening mode/);
  assert.throws(() => new Session({ black: human, white }, config, () => {}), /table32 artifact is unavailable/);
  writeFileSync(fallbackArtifact, 'changed');
  assert.throws(() => session.open(), /fallback artifact digest mismatch/);
});

test('table32 Advisor validates whole candidate sets and projects only scores and units', async t => {
  async function analyze(change, { mode = 'dictionary', board = INITIAL_BOARD } = {}) {
    const black = { ...human, advisor: { ...table32Settings, table32Opening: mode } };
    const session = new Session({ black, white: human }, { ...config, table32: {} }, () => {});
    session.board = board;
    session.advisorConfigIds.B = 'project-ai-advisor-v2:0123456789abcdef';
    const scores = legalMoves(board, 'B').map(move => ({ move, value: 2, exact: false, unit: 'disc_margin' }));
    session.advisorProcesses.B = { command: async () => JSON.stringify(change({
      schema_version: 2, score_contract: 'winner-empty-v1', position_id: `${session.sessionId}:0:advisor`, board,
      side: 'B', config_id: session.advisorConfigIds.B, outcome: 'move', exact: false, scores,
      current_value: { value: -4, exact: false, unit: 'disc_margin' }
    })), close() {} };
    session.beginAdvisor();
    await new Promise(resolve => setImmediate(resolve));
    const result = session.snapshot().advisor;
    session.close();
    return result;
  }

  await t.test('lookup and normal search retain their units', async () => {
    const lookedUp = await analyze(result => result);
    assert.equal(lookedUp.error, null);
    assert.deepEqual(lookedUp.currentValue, { value: -4, exact: false, unit: 'disc_margin' });
    assert.deepEqual(lookedUp.scores[0], { move: 'd3', value: 2, exact: false, unit: 'disc_margin' });
    const searched = await analyze(result => ({
      ...result, completed_depth: 2,
      scores: result.scores.map(score => ({ ...score, completed_depth: 2, unit: 'evaluation_points' }))
    }), { mode: 'model' });
    assert.equal(searched.error, null);
    assert.equal(searched.scores[0].unit, 'evaluation_points');
  });
  await t.test('rejects wrong settings, current evaluation, or mixed search and lookup', async () => {
    assert.match((await analyze(result => result, { mode: 'model' })).error, /invalid Advisor response/);
    assert.match((await analyze(result => ({ ...result, current_value: { ...result.current_value, unit: 'other' } }))).error,
      /invalid table32 current evaluation/);
    assert.match((await analyze(result => ({ ...result, config_id: 'other' }))).error, /invalid Advisor response/);
    assert.match((await analyze(result => {
      result.scores[0].completed_depth = 2;
      return result;
    })).error, /invalid table32 Advisor score/);
  });
  await t.test('accepts the exact margin only for a verified terminal child', async () => {
    const board = 'BW' + '.'.repeat(62);
    const exactResult = result => ({
      ...result, exact: true, scores: result.scores.map(score => ({ ...score, value: 64, exact: true }))
    });
    const terminal = await analyze(exactResult, { board });
    assert.equal(terminal.error, null);
    assert.deepEqual(terminal.scores, [{ move: 'c1', value: 64, exact: true, unit: 'disc_margin' }]);
    assert.match((await analyze(exactResult)).error, /invalid table32 Advisor score/);
  });
});
