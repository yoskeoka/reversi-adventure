use std::io::{self, BufRead, Write};
use std::sync::atomic::{AtomicU64, Ordering};

use reversi_ai::config::{AiConfig, DecisionMoveConfig};
use reversi_ai::eval::novice::NoviceEvaluator;
use reversi_ai::eval::strategic::StrategicEvaluator;
use reversi_ai::eval::strategic_profile::StrategicProfile;
use reversi_ai::eval::table32::{phase, PartialTable32Evaluator, Table32Evaluator};
use reversi_ai::eval::trained::TrainedEvaluator;
use reversi_ai::eval::{BoardEvaluator, EvalResult, PositionScore, ScoreUnit};
use reversi_ai::explain::{observe_candidate, CandidateNext};
use reversi_ai::search::{AnalysisScore, SearchBudget, SearchEngine, SearchOutcome, SearchResult};
use reversi_engine::board::Board;
use reversi_engine::moves;
use reversi_engine::types::{Color, Position};
use reversi_engine::xot::XotList;
use std::time::{Duration, Instant};

fn usage() -> &'static str {
    "usage: reversi-ai-cli [--evaluator strategic|novice|trained|trained-table32|trained-table32-partial] [--strategic-profile PATH] [--trained-artifact PATH] [--fallback-artifact PATH] [--table32-opening model|dictionary] [--opening-depth N] \
--midgame-depth N --endgame-depth N [--exact-solver-empty-squares N] \
[--profile strong-engine-hcap-v1] [--time-limit-ms N] [--node-limit N] [--node-limit-only N] [--unbounded-search] [--exact-cache-scope turn|game] [--trace-table32-phases] [--trace-strategic-features] (default cache scope: turn; explicit game is diagnostic only)\n\nadvisor mode: --advisor-analysis [--print-advisor-config-id | --strategic-ga-analysis-v2] --opening-depth N --midgame-depth N --exact-solver-empty-squares N\n\ndecision-move match mode: --decision-move-phases --opening-depth N --midgame-depth N --exact-solver-empty-squares N\n\nstdin/stdout protocol: position_id<TAB>64-char-board<TAB>B|W -> position_id<TAB>move|pass (advisor: JSON v2)\n\nXOT opening mode: --xot-opening [large|small]"
}

fn parse_u8(value: &str, option: &str) -> Result<u8, String> {
    let parsed = value
        .parse::<u8>()
        .map_err(|_| format!("{option} expects a positive unsigned 8-bit integer"))?;
    if parsed == 0 {
        return Err(format!(
            "{option} expects a positive unsigned 8-bit integer"
        ));
    }
    Ok(parsed)
}

fn parse_u32(value: &str, option: &str) -> Result<u32, String> {
    value
        .parse::<u32>()
        .map_err(|_| format!("{option} expects an unsigned 32-bit integer"))
}

fn parse_u64(value: &str, option: &str) -> Result<u64, String> {
    value
        .parse::<u64>()
        .map_err(|_| format!("{option} expects an unsigned 64-bit integer"))
}

struct CliArgs {
    evaluator: String,
    strategic_profile: Option<String>,
    trained_artifact: Option<String>,
    fallback_artifact: Option<String>,
    table32_dictionary: bool,
    config: AiConfig,
    time_limit: Duration,
    node_limit: Option<u64>,
    node_limit_only: Option<u64>,
    unbounded_search: bool,
    advisor_config: Option<DecisionMoveConfig>,
    decision_move_config: Option<DecisionMoveConfig>,
    print_advisor_config_id: bool,
    strategic_ga_analysis: bool,
    exact_cache_scope: String,
    trace_table32_phases: bool,
    trace_strategic_features: bool,
}

fn parse_args_from(mut args: impl Iterator<Item = String>) -> Result<CliArgs, String> {
    let mut evaluator = String::from("strategic");
    let mut strategic_profile = None;
    let mut opening_depth = 3;
    let mut midgame_depth = 4;
    let mut endgame_depth = 6;
    let mut exact_solver_empty_squares = AiConfig::DEFAULT_EXACT_SOLVER_EMPTY_SQUARES;
    let mut time_limit = Duration::from_secs(30);
    let mut node_limit = None;
    let mut node_limit_only = None;
    let mut unbounded_search = false;
    let mut explicit_search_limit = false;
    let mut exact_cache_scope = String::from("turn");
    let mut trace_table32_phases = false;
    let mut trace_strategic_features = false;
    let mut profile = None;
    let mut has_explicit_config = false;
    let mut has_endgame_depth = false;
    let mut advisor_analysis = false;
    let mut print_advisor_config_id = false;
    let mut strategic_ga_analysis = false;
    let mut decision_move_phases = false;
    let mut trained_artifact = None;
    let mut fallback_artifact = None;
    let mut table32_dictionary = None;

    while let Some(option) = args.next() {
        let mut value = || {
            args.next()
                .ok_or_else(|| format!("{option} requires a value"))
        };
        match option.as_str() {
            "--help" | "-h" => {
                println!("{}", usage());
                std::process::exit(0);
            }
            "--evaluator" => evaluator = value()?,
            "--strategic-profile" => strategic_profile = Some(value()?),
            "--opening-depth" => {
                opening_depth = parse_u8(&value()?, "--opening-depth")?;
                has_explicit_config = true;
            }
            "--midgame-depth" => {
                midgame_depth = parse_u8(&value()?, "--midgame-depth")?;
                has_explicit_config = true;
            }
            "--endgame-depth" => {
                endgame_depth = parse_u8(&value()?, "--endgame-depth")?;
                has_explicit_config = true;
                has_endgame_depth = true;
            }
            "--exact-solver-empty-squares" => {
                exact_solver_empty_squares = parse_u32(&value()?, "--exact-solver-empty-squares")?;
                has_explicit_config = true;
            }
            "--trained-artifact" => trained_artifact = Some(value()?),
            "--fallback-artifact" => fallback_artifact = Some(value()?),
            "--table32-opening" => {
                table32_dictionary = Some(match value()?.as_str() {
                    "model" => false,
                    "dictionary" => true,
                    _ => return Err("--table32-opening must be model or dictionary".into()),
                });
            }
            "--time-limit-ms" => {
                time_limit = Duration::from_millis(parse_u64(&value()?, "--time-limit-ms")?);
                explicit_search_limit = true;
            }
            "--node-limit" => {
                node_limit = Some(parse_u64(&value()?, "--node-limit")?);
                explicit_search_limit = true;
            }
            "--node-limit-only" => {
                let limit = parse_u64(&value()?, "--node-limit-only")?;
                if limit == 0 {
                    return Err("--node-limit-only expects a positive integer".into());
                }
                node_limit_only = Some(limit);
            }
            "--unbounded-search" => unbounded_search = true,
            "--exact-cache-scope" => exact_cache_scope = value()?,
            "--trace-table32-phases" => trace_table32_phases = true,
            "--trace-strategic-features" => trace_strategic_features = true,
            "--profile" => profile = Some(value()?),
            "--advisor-analysis" => advisor_analysis = true,
            "--print-advisor-config-id" => print_advisor_config_id = true,
            "--strategic-ga-analysis-v2" => strategic_ga_analysis = true,
            "--decision-move-phases" => decision_move_phases = true,
            _ => return Err(format!("unknown option {option}\n{}", usage())),
        }
    }

    if !matches!(
        evaluator.as_str(),
        "strategic" | "novice" | "trained" | "trained-table32" | "trained-table32-partial"
    ) {
        return Err(format!("unknown evaluator {evaluator:?}"));
    }
    if unbounded_search && explicit_search_limit {
        return Err("--unbounded-search conflicts with --time-limit-ms and --node-limit".into());
    }
    if node_limit_only.is_some() && (unbounded_search || explicit_search_limit) {
        return Err(
            "--node-limit-only conflicts with --time-limit-ms, --node-limit, or --unbounded-search"
                .into(),
        );
    }
    if strategic_profile.is_some() && evaluator != "strategic" {
        return Err("--strategic-profile requires --evaluator strategic".into());
    }
    if trace_strategic_features && (strategic_profile.is_none() || print_advisor_config_id) {
        return Err(
            "--trace-strategic-features requires a Strategic profile and position input".into(),
        );
    }
    if matches!(
        evaluator.as_str(),
        "trained" | "trained-table32" | "trained-table32-partial"
    ) && trained_artifact.is_none()
    {
        return Err(
            "--evaluator trained or trained-table32 requires --trained-artifact PATH".to_string(),
        );
    }
    if !matches!(
        evaluator.as_str(),
        "trained" | "trained-table32" | "trained-table32-partial"
    ) && trained_artifact.is_some()
    {
        return Err(
            "--trained-artifact requires --evaluator trained or trained-table32".to_string(),
        );
    }
    if (evaluator == "trained-table32-partial") != fallback_artifact.is_some() {
        return Err("--fallback-artifact is required only for trained-table32-partial".into());
    }
    if table32_dictionary.is_some()
        && !matches!(
            evaluator.as_str(),
            "trained-table32" | "trained-table32-partial"
        )
    {
        return Err("--table32-opening requires a table32 evaluator".into());
    }
    if trace_table32_phases
        && (advisor_analysis
            || !matches!(
                evaluator.as_str(),
                "trained-table32" | "trained-table32-partial"
            ))
    {
        return Err("--trace-table32-phases requires a table32 match evaluator".into());
    }
    if !matches!(exact_cache_scope.as_str(), "game" | "turn") {
        return Err("--exact-cache-scope must be game or turn".to_string());
    }
    if exact_cache_scope == "game" && advisor_analysis {
        return Err(
            "advisor mode does not accept diagnostic --exact-cache-scope game; use turn".into(),
        );
    }
    if advisor_analysis && (profile.is_some() || has_endgame_depth) {
        return Err("advisor mode does not accept --profile or --endgame-depth".into());
    }
    if print_advisor_config_id && !advisor_analysis {
        return Err("--print-advisor-config-id requires --advisor-analysis".into());
    }
    if strategic_ga_analysis
        && (!advisor_analysis
            || print_advisor_config_id
            || evaluator != "strategic"
            || node_limit_only.is_none()
            || opening_depth != midgame_depth)
    {
        return Err("--strategic-ga-analysis-v2 requires Strategic advisor input, uniform depth and --node-limit-only".into());
    }
    if decision_move_phases && (advisor_analysis || profile.is_some() || has_endgame_depth) {
        return Err(
            "--decision-move-phases does not accept --advisor-analysis, --profile, or --endgame-depth"
                .into(),
        );
    }
    let advisor_config = advisor_analysis
        .then(|| DecisionMoveConfig::new(opening_depth, midgame_depth, exact_solver_empty_squares))
        .transpose()?;
    let decision_move_config = decision_move_phases
        .then(|| DecisionMoveConfig::new(opening_depth, midgame_depth, exact_solver_empty_squares))
        .transpose()?;
    let config = match profile.as_deref() {
        None => AiConfig::new(opening_depth, midgame_depth, endgame_depth)
            .with_exact_solver_empty_squares(exact_solver_empty_squares),
        Some("strong-engine-hcap-v1") if has_explicit_config => {
            return Err("--profile strong-engine-hcap-v1 conflicts with explicit depth or exact-solver settings".to_string())
        }
        Some("strong-engine-hcap-v1") => AiConfig::strong_engine_hcap_v1(),
        Some(name) => return Err(format!("unknown profile {name:?}")),
    };
    Ok(CliArgs {
        evaluator,
        strategic_profile,
        trained_artifact,
        fallback_artifact,
        table32_dictionary: table32_dictionary.unwrap_or(false),
        config,
        time_limit,
        node_limit,
        node_limit_only,
        unbounded_search,
        advisor_config,
        decision_move_config,
        print_advisor_config_id,
        strategic_ga_analysis,
        exact_cache_scope,
        trace_table32_phases,
        trace_strategic_features,
    })
}

fn match_config_for_board(args: &CliArgs, board: &Board) -> AiConfig {
    if let Some(phases) = args.decision_move_config {
        let stones = board.count(Color::Black) + board.count(Color::White);
        phases.search_config_for_stones(stones)
    } else {
        args.config
    }
}

fn search_budget(args: &CliArgs) -> SearchBudget {
    if let Some(limit) = args.node_limit_only {
        return SearchBudget::with_node_limit_only(limit);
    }
    let mut budget = if args.unbounded_search {
        SearchBudget::unbounded()
    } else {
        SearchBudget::with_time_limit(args.time_limit)
    };
    if let Some(limit) = args.node_limit {
        budget = budget.with_node_limit(limit);
    }
    budget
}

fn parse_color(value: &str) -> Result<Color, String> {
    match value {
        "B" => Ok(Color::Black),
        "W" => Ok(Color::White),
        _ => Err(format!("side must be B or W, got {value:?}")),
    }
}

fn board_from_flat_string(flat: &str) -> Result<Board, String> {
    if flat.len() != 64 || !flat.chars().all(|cell| matches!(cell, 'B' | 'W' | '.')) {
        return Err("board must contain exactly 64 characters from B, W, and .".to_string());
    }
    let rows = flat
        .as_bytes()
        .chunks(8)
        .map(|row| std::str::from_utf8(row).expect("board was validated"))
        .collect::<Vec<_>>()
        .join("\n");
    Board::from_string(&rows)
}

fn move_name(position: Position) -> String {
    format!("{}{}", (b'a' + position.col) as char, position.row + 1)
}

fn choose_move<E: BoardEvaluator + ?Sized>(
    engine: &mut SearchEngine,
    evaluator: &E,
    board: &Board,
    color: Color,
    config: &AiConfig,
    budget: &SearchBudget,
) -> (String, SearchResult) {
    let result = engine.search_with_budget(board, color, evaluator, config, budget);
    let selected = match result.outcome {
        SearchOutcome::Move(position) => move_name(position),
        SearchOutcome::Pass | SearchOutcome::GameOver => "pass".to_string(),
    };
    (selected, result)
}

struct StrategicTraceSearch<'a> {
    outcome: SearchOutcome,
    score: Option<i32>,
    completed_depth: u8,
    nodes: u64,
    exact: bool,
    scores: &'a [AnalysisScore],
}

fn trace_strategic_features(
    evaluator: &dyn BoardEvaluator,
    position_id: &str,
    board: &Board,
    color: Color,
    search: StrategicTraceSearch<'_>,
) {
    let board_features = evaluator
        .strategic_board_features(board, color)
        .expect("trace requires an extended profile");
    let (outcome, selected) = match search.outcome {
        SearchOutcome::Move(position) => ("move", Some(position)),
        SearchOutcome::Pass => ("pass", None),
        SearchOutcome::GameOver => ("game_over", None),
    };
    let candidates = moves::generated_moves(board, color)
        .into_iter()
        .map(|candidate| {
            let position = candidate.position;
            let analysis = search
                .scores
                .iter()
                .find(|score| score.position == position);
            let is_selected = selected == Some(position);
            let value =
                analysis
                    .map(|score| score.value)
                    .or(if is_selected { search.score } else { None });
            let adjustment = analysis
                .map(|score| score.adjustment)
                .or_else(|| value.map(|_| 0));
            serde_json::json!({
                "move": move_name(position),
                "features": evaluator.strategic_move_features(board, color, position),
                "base_value": value.zip(adjustment).map(|(value, adjustment)| value - adjustment),
                "adjustment": adjustment,
                "value": value,
                "completed_depth": analysis
                    .map(|score| score.completed_depth)
                    .or_else(|| value.map(|_| search.completed_depth)),
                "exact": analysis
                    .map(|score| score.exact)
                    .or_else(|| value.map(|_| search.exact)),
            })
        })
        .collect::<Vec<_>>();
    let report = serde_json::json!({
        "position_id": position_id,
        "outcome": outcome,
        "selected": selected.map(move_name),
        "score": search.score,
        "phase": board_features.phase,
        "completed_depth": search.completed_depth,
        "nodes": search.nodes,
        "exact": search.exact,
        "comparison_complete": !candidates.is_empty() && search.scores.len() == candidates.len(),
        "board_features": board_features,
        "candidates": candidates,
    });
    eprintln!("strategic_features_v1\t{report}");
}

fn print_xot_opening(mut args: impl Iterator<Item = String>) -> Result<(), String> {
    let list = match args.next().as_deref() {
        None => XotList::default(),
        Some("large") => XotList::Large,
        Some("small") => XotList::Small,
        Some(value) => return Err(format!("unknown XOT list {value:?}")),
    };
    if args.next().is_some() {
        return Err("usage: reversi-ai-cli --xot-opening [large|small]".into());
    }
    let opening = list.random().map_err(|error| error.to_string())?;
    let game = opening.game();
    let turn = match game.current_turn() {
        Color::Black => "B",
        Color::White => "W",
    };
    println!(
        "{}",
        serde_json::json!({
            "notation": opening.notation(),
            "board": game.board().to_board_string().replace('\n', ""),
            "turn": turn,
        })
    );
    Ok(())
}

struct TracedTable32<'a, E> {
    evaluator: E,
    selected_phase: fn(&E, &Board) -> Option<usize>,
    phases: &'a AtomicU64,
}

impl<E: BoardEvaluator> BoardEvaluator for TracedTable32<'_, E> {
    fn evaluate(&self, board: &Board, color: Color) -> EvalResult {
        let result = self.evaluator.evaluate(board, color);
        if let Some(selected) = (self.selected_phase)(&self.evaluator, board) {
            self.phases.fetch_or(1 << selected, Ordering::Relaxed);
        }
        result
    }

    fn name(&self) -> &str {
        self.evaluator.name()
    }

    fn context_fingerprint(&self) -> u64 {
        self.evaluator.context_fingerprint()
    }

    fn table32_position_score(&self, board: &Board, color: Color) -> Option<PositionScore> {
        self.evaluator.table32_position_score(board, color)
    }

    fn heuristic_score_unit(&self) -> ScoreUnit {
        self.evaluator.heuristic_score_unit()
    }

    fn opening_dictionary_covers_phase(&self, phase: usize) -> bool {
        self.evaluator.opening_dictionary_covers_phase(phase)
    }

    fn opening_score(&self, board: &Board, turn: Color) -> Option<i32> {
        self.evaluator.opening_score(board, turn)
    }
}

fn table32_match_evaluator<'a, E: BoardEvaluator + 'a>(
    evaluator: E,
    selected_phase: fn(&E, &Board) -> Option<usize>,
    trace: Option<&'a AtomicU64>,
) -> Box<dyn BoardEvaluator + 'a> {
    match trace {
        Some(phases) => Box::new(TracedTable32 {
            evaluator,
            selected_phase,
            phases,
        }),
        None => Box::new(evaluator),
    }
}

fn main() -> Result<(), String> {
    let mut args = std::env::args().skip(1).peekable();
    if args.peek().is_some_and(|arg| arg == "--xot-opening") {
        args.next();
        return print_xot_opening(args);
    }
    let args = parse_args_from(args)?;
    let evaluated_phases = AtomicU64::new(0);
    let trace = args.trace_table32_phases.then_some(&evaluated_phases);
    let evaluator: Box<dyn BoardEvaluator> = match args.evaluator.as_str() {
        "strategic" => Box::new(match args.strategic_profile.as_deref() {
            Some(path) => {
                let profile = StrategicProfile::from_path(path)?;
                if args.trace_strategic_features && !profile.is_extended() {
                    return Err("--trace-strategic-features requires a version 2 profile".into());
                }
                StrategicEvaluator::with_profile(profile)
            }
            None => StrategicEvaluator::new(),
        }),
        "novice" => Box::new(NoviceEvaluator::new()),
        "trained" => Box::new(
            TrainedEvaluator::from_path(
                args.trained_artifact
                    .as_deref()
                    .expect("trained path was validated"),
            )
            .map_err(|error| error.to_string())?,
        ),
        "trained-table32" => {
            let mut evaluator = Table32Evaluator::from_path(
                args.trained_artifact
                    .as_deref()
                    .expect("table32 path was validated"),
            )?;
            if args.table32_dictionary {
                evaluator = evaluator.with_opening_dictionary()?;
            }
            table32_match_evaluator(evaluator, |_, board| Some(phase(board)), trace)
        }
        "trained-table32-partial" => {
            let mut evaluator = PartialTable32Evaluator::from_path(
                args.trained_artifact
                    .as_deref()
                    .expect("partial path was validated"),
                Box::new(
                    TrainedEvaluator::from_path(
                        args.fallback_artifact
                            .as_deref()
                            .expect("fallback path was validated"),
                    )
                    .map_err(|error| error.to_string())?,
                ),
            )?;
            if args.table32_dictionary {
                evaluator = evaluator.with_opening_dictionary()?;
            }
            table32_match_evaluator(evaluator, PartialTable32Evaluator::selected_phase, trace)
        }
        _ => unreachable!("evaluator was checked while parsing arguments"),
    };
    if args.print_advisor_config_id {
        let config = args
            .advisor_config
            .as_ref()
            .expect("advisor mode was validated");
        println!(
            "{}",
            SearchEngine::advisor_config_id(evaluator.as_ref(), config)
        );
        return Ok(());
    }
    let mut engine = if args.exact_cache_scope == "game" {
        SearchEngine::with_diagnostic_game_exact_cache()
    } else {
        SearchEngine::new()
    };
    let stdin = io::stdin();
    let mut stdout = io::BufWriter::new(io::stdout().lock());

    for (line_number, line) in stdin.lock().lines().enumerate() {
        let line = line.map_err(|error| format!("stdin line {}: {error}", line_number + 1))?;
        if line.trim().is_empty() {
            continue;
        }
        let fields = line.split('\t').collect::<Vec<_>>();
        if fields[0] == "new_game" {
            if fields.len() != 2 || fields[1].is_empty() || fields[1].contains(['\r', '\n']) {
                return Err(format!(
                    "stdin line {} must be new_game<TAB>game_id",
                    line_number + 1
                ));
            }
            engine.new_game();
            writeln!(stdout, "new_game\t{}\tready", fields[1])
                .map_err(|error| format!("stdout: {error}"))?;
            stdout.flush().map_err(|error| format!("stdout: {error}"))?;
            continue;
        }
        if fields.len() != 3
            || fields[0].is_empty()
            || fields[0].contains('\r')
            || fields[0].contains('\n')
        {
            return Err(format!(
                "stdin line {} must be position_id<TAB>board<TAB>side",
                line_number + 1
            ));
        }
        let board = board_from_flat_string(fields[1])?;
        let color = parse_color(fields[2])?;
        let budget = search_budget(&args);
        if let Some(config) = &args.advisor_config {
            let decision_started = Instant::now();
            let analysis = if args.strategic_ga_analysis {
                engine
                    .analyze_same_depth_with_budget(
                        &board,
                        color,
                        evaluator.as_ref(),
                        config,
                        &budget,
                    )
                    .map_err(|error| format!("{}: {error}", fields[0]))?
            } else {
                engine.analyze_with_budget(&board, color, evaluator.as_ref(), config, &budget)?
            };
            let elapsed_us = decision_started.elapsed().as_micros();
            let outcome = match analysis.outcome {
                SearchOutcome::Move(_) => "move",
                SearchOutcome::Pass => "pass",
                SearchOutcome::GameOver => "game_over",
            };
            let current_value = evaluator.table32_position_score(&board, color);
            let scores = analysis
                .scores
                .iter()
                .map(|score| {
                    let mut candidate = serde_json::json!({
                        "move": move_name(score.position), "value": score.value,
                        "exact": score.exact,
                    });
                    if current_value.is_none() || score.completed_depth != 0 {
                        candidate["completed_depth"] = serde_json::json!(score.completed_depth);
                    }
                    if current_value.is_some() {
                        candidate["unit"] = serde_json::json!(score.unit.as_str());
                    }
                    if args.evaluator == "strategic" {
                        let observation = observe_candidate(&board, color, score.position)
                            .ok_or("Advisor returned an illegal candidate")?;
                        let next = match observation.next {
                            CandidateNext::OpponentMove => "opponent_move",
                            CandidateNext::OpponentPass => "opponent_pass",
                            CandidateNext::GameOver => "game_over",
                        };
                        candidate["observation"] = serde_json::json!({
                            "opponent_legal_moves": observation.opponent_legal_moves,
                            "opponent_corners": observation.opponent_corners.into_iter().map(move_name).collect::<Vec<_>>(),
                            "flipped_discs": observation.flipped_discs,
                            "openness": observation.openness,
                            "next": next,
                        });
                    }
                    Ok(candidate)
                })
                .collect::<Result<Vec<_>, &str>>()?;
            if args.trace_strategic_features {
                let best = if args.strategic_ga_analysis {
                    analysis
                        .scores
                        .iter()
                        .find(|score| analysis.outcome == SearchOutcome::Move(score.position))
                } else {
                    analysis.scores.iter().max_by_key(|score| {
                        (score.value, std::cmp::Reverse(score.position.bit_index()))
                    })
                };
                trace_strategic_features(
                    evaluator.as_ref(),
                    fields[0],
                    &board,
                    color,
                    StrategicTraceSearch {
                        outcome: best.map_or(analysis.outcome, |score| {
                            SearchOutcome::Move(score.position)
                        }),
                        score: best.map(|score| score.value),
                        completed_depth: analysis.completed_depth,
                        nodes: analysis.nodes_searched,
                        exact: analysis.exact,
                        scores: &analysis.scores,
                    },
                );
            }
            let mut response = serde_json::json!({
                "schema_version": 2, "score_contract": reversi_ai::search::SCORE_CONTRACT, "position_id": fields[0], "board": fields[1],
                "side": fields[2], "config_id": analysis.config_id, "outcome": outcome,
                "exact": analysis.exact, "scores": scores,
            });
            if current_value.is_none() || analysis.completed_depth != 0 {
                response["completed_depth"] = serde_json::json!(analysis.completed_depth);
            }
            if let Some(current) = current_value {
                response["current_value"] = serde_json::json!({
                    "value": current.value, "unit": current.unit.as_str(), "exact": current.exact,
                });
            }
            if args.strategic_ga_analysis {
                response["selected_move"] = serde_json::json!(match analysis.outcome {
                    SearchOutcome::Move(position) => Some(move_name(position)),
                    SearchOutcome::Pass | SearchOutcome::GameOver => None,
                });
                response["nodes"] = serde_json::json!(analysis.nodes_searched);
                response["elapsed_us"] = serde_json::json!(elapsed_us);
                io::stderr()
                    .flush()
                    .map_err(|error| format!("stderr: {error}"))?;
            }
            writeln!(stdout, "{response}").map_err(|error| format!("stdout: {error}"))?;
            stdout.flush().map_err(|error| format!("stdout: {error}"))?;
            continue;
        }
        if let Some(phases) = trace {
            phases.store(0, Ordering::Relaxed);
        }
        let decision_started = Instant::now();
        let match_config = match_config_for_board(&args, &board);
        let (move_name, search_result) = choose_move(
            &mut engine,
            evaluator.as_ref(),
            &board,
            color,
            &match_config,
            &budget,
        );
        if args.trace_strategic_features {
            trace_strategic_features(
                evaluator.as_ref(),
                fields[0],
                &board,
                color,
                StrategicTraceSearch {
                    outcome: search_result.outcome,
                    score: search_result.score,
                    completed_depth: search_result.completed_depth,
                    nodes: search_result.nodes_searched,
                    exact: search_result.exact,
                    scores: &search_result.root_scores,
                },
            );
        }
        let outcome = match search_result.outcome {
            SearchOutcome::Move(_) => "move",
            SearchOutcome::Pass => "pass",
            SearchOutcome::GameOver => "game_over",
        };
        let phase_trace = trace.map_or_else(String::new, |phases| {
            format!(
                "\ttable32_phase_mask={:015x}",
                phases.load(Ordering::Relaxed)
            )
        });
        let depth_diagnostic = if args.table32_dictionary
            && search_result.completed_depth == 0
            && !search_result.root_scores.is_empty()
        {
            String::new()
        } else {
            format!("\tcompleted_depth={}", search_result.completed_depth)
        };
        eprintln!(
            "search_diagnostic_v1\tposition_id={}\telapsed_us={}\tnodes={}\texact={}\tscore={}{}\toutcome={}\tcache_probes={}\tcache_hits={}\tcache_stores={}{}",
            fields[0],
            decision_started.elapsed().as_micros(),
            search_result.nodes_searched,
            search_result.exact,
            search_result.score.map_or_else(|| "none".to_string(), |score| score.to_string()),
            depth_diagnostic,
            outcome,
            search_result.exact_cache.probes,
            search_result.exact_cache.hits,
            search_result.exact_cache.stores,
            phase_trace,
        );
        eprintln!(
            "score_contract_v1\tposition_id={}\tscore_contract={}\tsearch_semantics_version={}",
            fields[0],
            reversi_ai::search::SCORE_CONTRACT,
            reversi_ai::search::SEARCH_SEMANTICS_VERSION,
        );
        eprintln!(
            "exact_cache_policy_v1\tposition_id={}\texact_cache_scope={}\texact_cache_policy={}",
            fields[0],
            args.exact_cache_scope,
            if args.exact_cache_scope == "game" {
                "diagnostic-game-v1"
            } else {
                "exact-cache-cross-decision-suspended-v1"
            },
        );
        io::stderr()
            .flush()
            .map_err(|error| format!("stderr: {error}"))?;
        writeln!(stdout, "{}\t{}", fields[0], move_name)
            .map_err(|error| format!("stdout: {error}"))?;
        stdout.flush().map_err(|error| format!("stdout: {error}"))?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn args(options: &[&str]) -> Result<CliArgs, String> {
        parse_args_from(options.iter().map(|option| option.to_string()))
    }

    fn board_with_stones(stones: usize) -> Board {
        let flat = format!("{}{}", "B".repeat(stones), ".".repeat(64 - stones));
        board_from_flat_string(&flat).unwrap()
    }

    #[test]
    fn table32_opening_is_explicit_and_defaults_to_the_model() {
        let model = [
            "--evaluator",
            "trained-table32",
            "--trained-artifact",
            "model.json",
        ];
        assert!(!args(&model).unwrap().table32_dictionary);
        assert!(
            args(&[model.as_slice(), &["--table32-opening", "dictionary"]].concat())
                .unwrap()
                .table32_dictionary
        );
        assert!(args(&[model.as_slice(), &["--table32-opening", "other"]].concat()).is_err());
        assert!(args(&["--table32-opening", "model"]).is_err());
    }

    #[test]
    fn strategic_feature_trace_requires_a_profile_and_position_input() {
        assert!(args(&["--trace-strategic-features"]).is_err());
        let options = [
            "--strategic-profile",
            "candidate.json",
            "--trace-strategic-features",
        ];
        assert!(args(&options).unwrap().trace_strategic_features);
        assert!(args(
            &[
                &options[..],
                &["--advisor-analysis", "--print-advisor-config-id"]
            ]
            .concat()
        )
        .is_err());
    }

    #[test]
    fn ga_analysis_requires_uniform_fixed_node_strategic_advisor_input() {
        let options = [
            "--strategic-ga-analysis-v2",
            "--advisor-analysis",
            "--opening-depth",
            "4",
            "--node-limit-only",
            "10000",
        ];
        assert!(args(&options).unwrap().strategic_ga_analysis);
        assert!(!args(&options[1..]).unwrap().strategic_ga_analysis);
        assert!(args(&options[..4]).is_err());
        for conflicting in [
            &["--evaluator", "novice"][..],
            &["--midgame-depth", "3"],
            &["--print-advisor-config-id"],
            &["--exact-cache-scope", "game"],
        ] {
            assert!(args(&[&options[..], conflicting].concat()).is_err());
        }
    }

    #[test]
    fn table32_is_explicit_and_requires_its_artifact() {
        assert!(args(&["--evaluator", "trained-table32"]).is_err());
        let parsed = args(&[
            "--evaluator",
            "trained-table32",
            "--trained-artifact",
            "candidate.json",
        ])
        .unwrap();
        assert_eq!(parsed.evaluator, "trained-table32");
        assert_eq!(parsed.trained_artifact.as_deref(), Some("candidate.json"));
        assert!(args(&["--trained-artifact", "candidate.json"]).is_err());
    }

    #[test]
    fn opening_search_records_the_table32_leaf_phase() {
        assert!(args(&["--trace-table32-phases"]).is_err());
        let fixture: serde_json::Value =
            serde_json::from_str(include_str!("../../data/table32-fixture.json")).unwrap();
        let trace = AtomicU64::new(0);
        let evaluator = table32_match_evaluator(
            Table32Evaluator::from_json_value(fixture["artifact"].clone()).unwrap(),
            |_, board| Some(phase(board)),
            Some(&trace),
        );
        let config = AiConfig::new(1, 1, 1).with_exact_solver_empty_squares(0);
        let (_, result) = choose_move(
            &mut SearchEngine::new(),
            evaluator.as_ref(),
            &Board::new(),
            Color::Black,
            &config,
            &SearchBudget::unbounded(),
        );
        assert_eq!(result.completed_depth, 1);
        let phases = trace.load(Ordering::Relaxed);
        assert_ne!(phases & (1 << 1), 0);
        assert_eq!(phases >> 2, 0);
    }

    #[test]
    fn partial_table32_requires_both_artifacts() {
        assert!(args(&[
            "--evaluator",
            "trained-table32-partial",
            "--trained-artifact",
            "partial.json"
        ])
        .is_err());
        assert!(args(&["--fallback-artifact", "legacy.json"]).is_err());
        let parsed = args(&[
            "--evaluator",
            "trained-table32-partial",
            "--trained-artifact",
            "partial.json",
            "--fallback-artifact",
            "legacy.json",
        ])
        .unwrap();
        assert_eq!(parsed.fallback_artifact.as_deref(), Some("legacy.json"));
    }

    #[test]
    fn shallow_heuristic_search_finishes_requested_depth_with_one_empty() {
        let board = board_from_flat_string(&format!("WB.{}", "W".repeat(61))).unwrap();
        let evaluator = StrategicEvaluator::new();
        let config = AiConfig::new(4, 4, 4).with_exact_solver_empty_squares(0);
        let (selected, result) = choose_move(
            &mut SearchEngine::new(),
            &evaluator,
            &board,
            Color::White,
            &config,
            &SearchBudget::unbounded(),
        );
        assert_eq!(selected, "c1");
        assert_eq!(result.completed_depth, 4);
        assert!(!result.exact);
        assert_eq!(result.score, Some(64));
    }

    #[test]
    fn unbounded_search_is_explicit_and_rejects_search_limits() {
        assert!(!args(&[]).unwrap().unbounded_search);
        assert!(args(&["--unbounded-search"]).unwrap().unbounded_search);
        assert!(args(&["--unbounded-search", "--time-limit-ms", "1000"]).is_err());
        assert!(args(&["--unbounded-search", "--node-limit", "1000"]).is_err());
    }

    #[test]
    fn node_limit_only_accepts_positive_limits_and_rejects_other_budgets() {
        assert!(args(&["--node-limit-only", "0"]).is_err());
        assert!(args(&["--node-limit-only", "-1"]).is_err());
        assert_eq!(
            args(&["--node-limit-only", "10000"])
                .unwrap()
                .node_limit_only,
            Some(10_000)
        );
        for incompatible in [
            vec!["--time-limit-ms", "1000"],
            vec!["--node-limit", "1000"],
            vec!["--unbounded-search"],
        ] {
            let mut options = vec!["--node-limit-only", "10000"];
            options.extend(incompatible);
            assert!(args(&options).is_err(), "{options:?}");
        }
        let combined = args(&["--node-limit", "1000", "--time-limit-ms", "500"]).unwrap();
        assert_eq!(combined.node_limit, Some(1_000));
        assert_eq!(combined.time_limit, Duration::from_millis(500));
        assert_eq!(combined.node_limit_only, None);
    }

    #[test]
    fn unbounded_search_completes_the_configured_depth() {
        let evaluator = StrategicEvaluator::new();
        let config = AiConfig::new(2, 2, 2);
        let budget = search_budget(&args(&["--unbounded-search"]).unwrap());
        let (_, result) = choose_move(
            &mut SearchEngine::new(),
            &evaluator,
            &Board::new(),
            Color::Black,
            &config,
            &budget,
        );
        assert_eq!(result.completed_depth, 2);
    }

    #[test]
    fn exact_cache_game_is_explicit_diagnostic_opt_in() {
        assert_eq!(args(&[]).unwrap().exact_cache_scope, "turn");
        assert_eq!(
            args(&["--exact-cache-scope", "turn"])
                .unwrap()
                .exact_cache_scope,
            "turn"
        );
        assert_eq!(
            args(&["--exact-cache-scope", "game"])
                .unwrap()
                .exact_cache_scope,
            "game"
        );
        assert!(args(&["--exact-cache-scope", "persistent"]).is_err());
        assert!(args(&["--advisor-analysis", "--exact-cache-scope", "game"]).is_err());
        assert!(args(&["--advisor-analysis", "--exact-cache-scope", "turn"]).is_ok());
    }

    #[test]
    fn decision_move_match_uses_move_number_boundaries_and_exact_threshold() {
        let parsed = args(&[
            "--decision-move-phases",
            "--opening-depth",
            "2",
            "--midgame-depth",
            "5",
            "--exact-solver-empty-squares",
            "0",
        ])
        .unwrap();
        for stones in [4, 23] {
            let config = match_config_for_board(&parsed, &board_with_stones(stones));
            assert_eq!(config.depth_for_phase(stones as u32), 2);
            assert_eq!(config.exact_solver_empty_squares, 0);
        }
        for stones in [24, 63] {
            let config = match_config_for_board(&parsed, &board_with_stones(stones));
            assert_eq!(config.depth_for_phase(stones as u32), 5);
            assert_eq!(config.exact_solver_empty_squares, 0);
        }
        let threshold_16 = args(&[
            "--decision-move-phases",
            "--exact-solver-empty-squares",
            "16",
        ])
        .unwrap();
        assert_eq!(
            match_config_for_board(&threshold_16, &board_with_stones(48))
                .exact_solver_empty_squares,
            16
        );
    }

    #[test]
    fn decision_move_match_rejects_unavailable_settings() {
        for options in [
            vec!["--decision-move-phases", "--endgame-depth", "2"],
            vec![
                "--decision-move-phases",
                "--profile",
                "strong-engine-hcap-v1",
            ],
            vec!["--decision-move-phases", "--advisor-analysis"],
            vec!["--decision-move-phases", "--opening-depth", "13"],
            vec![
                "--decision-move-phases",
                "--exact-solver-empty-squares",
                "31",
            ],
        ] {
            assert!(args(&options).is_err(), "{options:?}");
        }
    }

    #[test]
    fn match_and_advisor_accept_identical_inclusive_limits() {
        for mode in ["--decision-move-phases", "--advisor-analysis"] {
            for (opening, midgame, exact, accepted) in [
                ("1", "1", "0", true),
                ("12", "16", "30", true),
                ("0", "1", "0", false),
                ("13", "1", "0", false),
                ("1", "0", "0", false),
                ("1", "17", "0", false),
                ("1", "1", "31", false),
            ] {
                let parsed = args(&[
                    mode,
                    "--opening-depth",
                    opening,
                    "--midgame-depth",
                    midgame,
                    "--exact-solver-empty-squares",
                    exact,
                ]);
                assert_eq!(
                    parsed.is_ok(),
                    accepted,
                    "{mode}: {opening}/{midgame}/{exact}"
                );
                if accepted {
                    let parsed = parsed.unwrap();
                    let config = parsed
                        .advisor_config
                        .or(parsed.decision_move_config)
                        .unwrap();
                    assert_eq!(config.opening_depth, opening.parse::<u8>().unwrap());
                    assert_eq!(config.midgame_depth, midgame.parse::<u8>().unwrap());
                    for stones in [23, 24, 33, 34] {
                        let search = config.search_config_for_stones(stones);
                        assert_eq!(
                            search.exact_solver_empty_squares,
                            exact.parse::<u32>().unwrap()
                        );
                        assert_eq!(
                            search.depth_for_phase(stones),
                            if stones <= 23 {
                                config.opening_depth
                            } else {
                                config.midgame_depth
                            }
                        );
                    }
                }
            }
        }
    }

    #[test]
    fn ordinary_match_retains_existing_phase_policy() {
        let args = args(&[
            "--opening-depth",
            "2",
            "--midgame-depth",
            "5",
            "--endgame-depth",
            "7",
        ])
        .unwrap();
        assert!(args.decision_move_config.is_none());
        assert_eq!(
            match_config_for_board(&args, &board_with_stones(23)).depth_for_phase(23),
            5
        );
        assert_eq!(
            match_config_for_board(&args, &board_with_stones(45)).depth_for_phase(45),
            7
        );
    }
}
