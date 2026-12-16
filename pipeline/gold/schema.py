"""DuckDB schema DDL for the gold layer."""

SCHEMA_SQL = """
-- ─────────────────────────────────────────────
-- Dimensions
-- ─────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS dim_teams (
    team_abbr       VARCHAR PRIMARY KEY,
    team_name       VARCHAR,
    team_nick       VARCHAR,
    team_conf       VARCHAR,
    team_division   VARCHAR,
    team_color      VARCHAR,
    team_color2     VARCHAR,
    team_logo_url   VARCHAR,
    team_wordmark   VARCHAR
);

CREATE TABLE IF NOT EXISTS dim_players (
    gsis_id         VARCHAR PRIMARY KEY,
    display_name    VARCHAR,
    first_name      VARCHAR,
    last_name       VARCHAR,
    position        VARCHAR,
    position_group  VARCHAR,
    birth_date      DATE,
    height          INTEGER,
    weight          INTEGER,
    college         VARCHAR,
    high_school     VARCHAR,
    draft_year      SMALLINT,
    draft_round     SMALLINT,
    draft_pick      SMALLINT,
    draft_club      VARCHAR,
    esb_id          VARCHAR,
    pfr_id          VARCHAR,
    pff_id          VARCHAR,
    sleeper_id      VARCHAR,
    sportradar_id   VARCHAR,
    yahoo_id        VARCHAR,
    rotowire_id     VARCHAR,
    fantasy_data_id VARCHAR,
    status          VARCHAR,
    years_exp       SMALLINT,
    rookie_year     SMALLINT
);

CREATE TABLE IF NOT EXISTS dim_games (
    game_id         VARCHAR PRIMARY KEY,  -- nflverse format: "YYYY_WW_AWAY_HOME"
    season          SMALLINT,
    week            SMALLINT,
    game_type       VARCHAR,              -- REG, POST, SB, etc.
    gameday         DATE,
    gametime        VARCHAR,
    home_team       VARCHAR,
    away_team       VARCHAR,
    home_score      SMALLINT,
    away_score      SMALLINT,
    result          SMALLINT,             -- home_score - away_score
    total           SMALLINT,
    overtime        BOOLEAN,
    stadium         VARCHAR,
    location        VARCHAR,              -- home/away/neutral
    roof            VARCHAR,
    surface         VARCHAR,
    temp            SMALLINT,
    wind            SMALLINT,
    spread_line     FLOAT,
    total_line      FLOAT,
    div_game        BOOLEAN,
    weekday         VARCHAR,
    away_rest       SMALLINT,
    home_rest       SMALLINT,
    away_moneyline  INTEGER,
    home_moneyline  INTEGER,
    away_spread_odds INTEGER,
    home_spread_odds INTEGER,
    under_odds      INTEGER,
    over_odds       INTEGER,
    away_qb_id      VARCHAR,
    home_qb_id      VARCHAR,
    away_qb_name    VARCHAR,
    home_qb_name    VARCHAR,
    away_coach      VARCHAR,
    home_coach      VARCHAR,
    referee         VARCHAR,
    stadium_id      VARCHAR,
    old_game_id     VARCHAR,
    gsis            INTEGER,
    nfl_detail_id   VARCHAR,
    pfr             VARCHAR,
    pff             INTEGER,
    espn            VARCHAR,
    ftn             INTEGER,
    -- Pre-1999 games (1970-1998, from Pro-Football-Reference) are merged in
    -- here too. For them the nflverse-only columns are NULL; roof, surface,
    -- temp, wind, spread_line, total_line, weekday (and, where the scorebox
    -- was saved, stadium, gametime, coaches) come from the PFR boxscore page.
    boxscore_url    VARCHAR,
    humidity        SMALLINT,             -- % (PFR boxscores, pre-1999 only)
    attendance      INTEGER               -- (PFR boxscores, pre-1999 only)
);
ALTER TABLE dim_games ADD COLUMN IF NOT EXISTS humidity SMALLINT;
ALTER TABLE dim_games ADD COLUMN IF NOT EXISTS attendance INTEGER;

-- One row per scoring event (a touchdown's PAT/2-pt try is folded into its
-- row), coarser than fact_plays. source = 'pfr': PFR scoring summaries,
-- 1970 through part of 2007. source = 'nflverse': derived from nflverse
-- play-by-play for the remaining 2007+ games.
CREATE TABLE IF NOT EXISTS fact_game_scoring (
    game_id         VARCHAR,
    season          SMALLINT,
    gameday         DATE,
    play_seq        INTEGER,
    quarter         SMALLINT,
    time            VARCHAR,              -- seconds left in the quarter
    scoring_team    VARCHAR,
    home_score      SMALLINT,             -- running score after this play
    away_score      SMALLINT,
    description     VARCHAR,
    boxscore_url    VARCHAR,
    source          VARCHAR,              -- 'pfr' or 'nflverse'
    -- Structured fields: parsed from PFR's text, or built from nflverse
    -- play-by-play (description is then generated in PFR's style).
    scoring_type    VARCHAR,              -- touchdown, field_goal, safety, defensive_two_point
    scoring_method  VARCHAR,              -- pass, rush, interception_return, punt_return,
                                          -- defensive_fumble_recovery, field_goal, safety, ...
    yards           SMALLINT,             -- TD play / return yards, FG distance
    scorer          VARCHAR,              -- TD scorer, FG kicker (safety: credited player, nflverse only)
    scorer_id       VARCHAR,              -- gsis_id (nflverse rows only), likewise below
    passer          VARCHAR,              -- passing TDs
    passer_id       VARCHAR,
    try_type        VARCHAR,              -- kick, pass, run (NULL: no try recorded)
    try_result      VARCHAR,              -- good, failed
    try_player      VARCHAR,              -- kicker, or 2-pt runner/receiver
    try_player_id   VARCHAR,
    try_passer      VARCHAR,
    try_passer_id   VARCHAR,
    play_description VARCHAR,             -- nflverse's original play text (nflverse rows only)
    PRIMARY KEY (game_id, play_seq)
);
-- For databases created before these columns existed.
ALTER TABLE fact_game_scoring ADD COLUMN IF NOT EXISTS source VARCHAR;
ALTER TABLE fact_game_scoring ADD COLUMN IF NOT EXISTS scoring_type VARCHAR;
ALTER TABLE fact_game_scoring ADD COLUMN IF NOT EXISTS scoring_method VARCHAR;
ALTER TABLE fact_game_scoring ADD COLUMN IF NOT EXISTS yards SMALLINT;
ALTER TABLE fact_game_scoring ADD COLUMN IF NOT EXISTS scorer VARCHAR;
ALTER TABLE fact_game_scoring ADD COLUMN IF NOT EXISTS scorer_id VARCHAR;
ALTER TABLE fact_game_scoring ADD COLUMN IF NOT EXISTS passer VARCHAR;
ALTER TABLE fact_game_scoring ADD COLUMN IF NOT EXISTS passer_id VARCHAR;
ALTER TABLE fact_game_scoring ADD COLUMN IF NOT EXISTS try_type VARCHAR;
ALTER TABLE fact_game_scoring ADD COLUMN IF NOT EXISTS try_result VARCHAR;
ALTER TABLE fact_game_scoring ADD COLUMN IF NOT EXISTS try_player VARCHAR;
ALTER TABLE fact_game_scoring ADD COLUMN IF NOT EXISTS try_player_id VARCHAR;
ALTER TABLE fact_game_scoring ADD COLUMN IF NOT EXISTS try_passer VARCHAR;
ALTER TABLE fact_game_scoring ADD COLUMN IF NOT EXISTS try_passer_id VARCHAR;
ALTER TABLE fact_game_scoring ADD COLUMN IF NOT EXISTS play_description VARCHAR;

-- Full play-by-play for pre-1999 games, scraped from Pro-Football-Reference
-- boxscores (scripts/scrape-pfr-pbp.mjs). Not the same shape as fact_plays:
-- PFR gives only prose descriptions, so play_type, yards_gained, touchdown and
-- the player-role columns are parsed from `description` (free-text names).
-- Each name column has a matching *_id (gsis_id), matched by name against
-- nflverse rosters for the two teams that season (pipeline/historical_players.py);
-- NULL when no single player matches. PFR has no possession column:
-- posteam/defteam are inferred from PFR's expected-points values, scores and
-- field position, and drives follow from them (pipeline/silver/pfr_possession.py). exp_pts_* are PFR's own
-- expected-points values, not nflfastR's.
CREATE TABLE IF NOT EXISTS fact_historical_plays (
    game_id                 VARCHAR,
    play_seq                INTEGER,      -- order within the game, from 1
    season                  SMALLINT,
    week                    SMALLINT,
    game_type               VARCHAR,
    home_team               VARCHAR,      -- dim_games codes (historical: OAK, STL, ...)
    away_team               VARCHAR,
    posteam                 VARCHAR,      -- inferred: offense; kicking team on punts/FG/XP,
                                          -- receiving team on kickoffs (as in fact_plays)
    defteam                 VARCHAR,
    drive                   SMALLINT,     -- from 1 within the game; follows posteam
    quarter                 SMALLINT,     -- 5 = overtime
    clock                   VARCHAR,      -- 'MM:SS' left in quarter; often NULL in source
    down                    SMALLINT,
    ydstogo                 SMALLINT,
    yardline_side           VARCHAR,      -- whose side of the field the ball is on
    yardline                SMALLINT,     -- 1-50 from that side's goal line
    yardline_100            SMALLINT,     -- yards from the opponent's goal line (posteam's view)
    location_raw            VARCHAR,      -- PFR's original, e.g. 'NWE 35'
    away_score              SMALLINT,     -- running score after the play
    home_score              SMALLINT,
    description             VARCHAR,
    exp_pts_before          DOUBLE,
    exp_pts_after           DOUBLE,
    play_type               VARCHAR,      -- pass, run, punt, kickoff, field_goal, extra_point,
                                          -- qb_kneel, qb_spike, no_play, other; NULL for coin toss etc.
    two_point_attempt       BOOLEAN,
    yards_gained            SMALLINT,     -- pass/run/sack/kneel plays only
    touchdown               BOOLEAN,
    passer                  VARCHAR,
    passer_id               VARCHAR,
    rusher                  VARCHAR,
    rusher_id               VARCHAR,
    receiver                VARCHAR,
    receiver_id             VARCHAR,
    interceptor             VARCHAR,
    interceptor_id          VARCHAR,
    sacker                  VARCHAR,
    sacker_id               VARCHAR,
    kicker                  VARCHAR,
    kicker_id               VARCHAR,
    punter                  VARCHAR,
    punter_id               VARCHAR,
    returner                VARCHAR,
    returner_id             VARCHAR,
    tackler_1               VARCHAR,
    tackler_1_id            VARCHAR,
    tackler_2               VARCHAR,
    tackler_2_id            VARCHAR,
    forced_fumble_player    VARCHAR,
    forced_fumble_player_id VARCHAR,
    fumble_recovery_player  VARCHAR,
    fumble_recovery_player_id VARCHAR,
    penalized_player        VARCHAR,
    penalized_player_id     VARCHAR,
    boxscore_url            VARCHAR,
    posteam_score           SMALLINT,     -- score before the play, like fact_plays
    defteam_score           SMALLINT,
    game_seconds_remaining  INTEGER,      -- from clock (NULL when PFR has no time)
    half_seconds_remaining  INTEGER,
    -- Our model (pipeline/gold/win_probability.py), team with the ball:
    wp                      FLOAT,        -- win probability before the play, no pregame spread
    wpa                     FLOAT,
    vegas_wp                FLOAT,        -- with the Vegas line (or an Elo-based spread)
    vegas_wpa               FLOAT,
    PRIMARY KEY (game_id, play_seq)
);
ALTER TABLE fact_historical_plays ADD COLUMN IF NOT EXISTS wp FLOAT;
ALTER TABLE fact_historical_plays ADD COLUMN IF NOT EXISTS wpa FLOAT;
ALTER TABLE fact_historical_plays ADD COLUMN IF NOT EXISTS vegas_wp FLOAT;
ALTER TABLE fact_historical_plays ADD COLUMN IF NOT EXISTS vegas_wpa FLOAT;
ALTER TABLE fact_historical_plays ADD COLUMN IF NOT EXISTS posteam_score SMALLINT;
ALTER TABLE fact_historical_plays ADD COLUMN IF NOT EXISTS defteam_score SMALLINT;
ALTER TABLE fact_historical_plays ADD COLUMN IF NOT EXISTS game_seconds_remaining INTEGER;
ALTER TABLE fact_historical_plays ADD COLUMN IF NOT EXISTS half_seconds_remaining INTEGER;
-- For databases created before possession was inferred.
ALTER TABLE fact_historical_plays ADD COLUMN IF NOT EXISTS posteam VARCHAR;
ALTER TABLE fact_historical_plays ADD COLUMN IF NOT EXISTS defteam VARCHAR;
ALTER TABLE fact_historical_plays ADD COLUMN IF NOT EXISTS yardline_100 SMALLINT;
ALTER TABLE fact_historical_plays ADD COLUMN IF NOT EXISTS drive SMALLINT;
ALTER TABLE fact_historical_plays ADD COLUMN IF NOT EXISTS passer_id VARCHAR;
ALTER TABLE fact_historical_plays ADD COLUMN IF NOT EXISTS rusher_id VARCHAR;
ALTER TABLE fact_historical_plays ADD COLUMN IF NOT EXISTS receiver_id VARCHAR;
ALTER TABLE fact_historical_plays ADD COLUMN IF NOT EXISTS interceptor_id VARCHAR;
ALTER TABLE fact_historical_plays ADD COLUMN IF NOT EXISTS sacker_id VARCHAR;
ALTER TABLE fact_historical_plays ADD COLUMN IF NOT EXISTS kicker_id VARCHAR;
ALTER TABLE fact_historical_plays ADD COLUMN IF NOT EXISTS punter_id VARCHAR;
ALTER TABLE fact_historical_plays ADD COLUMN IF NOT EXISTS returner_id VARCHAR;
ALTER TABLE fact_historical_plays ADD COLUMN IF NOT EXISTS tackler_1_id VARCHAR;
ALTER TABLE fact_historical_plays ADD COLUMN IF NOT EXISTS tackler_2_id VARCHAR;
ALTER TABLE fact_historical_plays ADD COLUMN IF NOT EXISTS forced_fumble_player_id VARCHAR;
ALTER TABLE fact_historical_plays ADD COLUMN IF NOT EXISTS fumble_recovery_player_id VARCHAR;
ALTER TABLE fact_historical_plays ADD COLUMN IF NOT EXISTS penalized_player_id VARCHAR;

-- Season totals summed from fact_historical_plays (pipeline/gold/historical_stats.py),
-- checked against PFR's official season pages by scripts/check_historical_stats.py.
-- Columns match fact_player_season_stats / ref_team_stats where they overlap;
-- team codes are dim_games' historical codes. /v1/stats/season and /v1/stats/team
-- serve these for seasons before 1999.
CREATE TABLE IF NOT EXISTS fact_historical_player_season_stats (
    season                  SMALLINT,
    season_type             VARCHAR,      -- REG or POST
    player_id               VARCHAR,      -- gsis_id; NULL when the name didn't match a roster
    player_name             VARCHAR,      -- as written in PFR's play-by-play
    position                VARCHAR,      -- from fact_rosters
    team                    VARCHAR,      -- one row per player and team
    games                   SMALLINT,     -- games with any stat below
    completions             INTEGER,
    attempts                INTEGER,     -- incl. spikes and intentional grounding
    passing_yards           INTEGER,     -- gross
    passing_tds             INTEGER,
    passing_interceptions   INTEGER,
    sacks_suffered          INTEGER,
    sack_yards_lost         INTEGER,
    carries                 INTEGER,     -- incl. kneels and aborted snaps
    rushing_yards           INTEGER,
    rushing_tds             INTEGER,
    targets                 INTEGER,
    receptions              INTEGER,
    receiving_yards         INTEGER,
    receiving_tds           INTEGER,
    fumbles                 INTEGER,
    fumbles_lost            INTEGER,     -- recovered by the other team
    def_sacks               DOUBLE,      -- split sacks are 0.5 each
    def_sack_yards          DOUBLE,
    def_interceptions       INTEGER,
    def_interception_yards  INTEGER,
    def_interception_tds    INTEGER,     -- not in fact_player_season_stats
    def_fumbles_forced      INTEGER,
    fumble_recovery_own     INTEGER,
    fumble_recovery_opp     INTEGER,
    fumble_recovery_tds     INTEGER,
    fg_made                 INTEGER,
    fg_att                  INTEGER,
    fg_blocked              INTEGER,
    fg_long                 INTEGER,
    fg_made_0_19            INTEGER,
    fg_made_20_29           INTEGER,
    fg_made_30_39           INTEGER,
    fg_made_40_49           INTEGER,
    fg_made_50_59           INTEGER,
    fg_made_60_             INTEGER,
    fg_missed_0_19          INTEGER,
    fg_missed_20_29         INTEGER,
    fg_missed_30_39         INTEGER,
    fg_missed_40_49         INTEGER,
    fg_missed_50_59         INTEGER,
    fg_missed_60_           INTEGER,
    pat_made                INTEGER,
    pat_att                 INTEGER,
    punts                   INTEGER,     -- incl. blocked punts (0 yards)
    punt_yards              INTEGER,     -- gross
    punt_long               INTEGER,
    punts_blocked           INTEGER,     -- not in fact_player_season_stats
    kickoff_returns         INTEGER,
    kickoff_return_yards    INTEGER,
    kickoff_return_tds      INTEGER,
    punt_returns            INTEGER,
    punt_return_yards       INTEGER,
    punt_return_tds         INTEGER,
    source                  VARCHAR       -- 'pfr_pbp'
);

-- For databases created before defense and special teams were added.
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS fumbles INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS fumbles_lost INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS def_sacks DOUBLE;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS def_sack_yards DOUBLE;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS def_interceptions INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS def_interception_yards INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS def_interception_tds INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS def_fumbles_forced INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS fumble_recovery_own INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS fumble_recovery_opp INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS fumble_recovery_tds INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS fg_made INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS fg_att INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS fg_blocked INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS fg_long INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS fg_made_0_19 INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS fg_made_20_29 INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS fg_made_30_39 INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS fg_made_40_49 INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS fg_made_50_59 INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS fg_made_60_ INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS fg_missed_0_19 INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS fg_missed_20_29 INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS fg_missed_30_39 INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS fg_missed_40_49 INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS fg_missed_50_59 INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS fg_missed_60_ INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS pat_made INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS pat_att INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS punts INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS punt_yards INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS punt_long INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS punts_blocked INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS kickoff_returns INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS kickoff_return_yards INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS kickoff_return_tds INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS punt_returns INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS punt_return_yards INTEGER;
ALTER TABLE fact_historical_player_season_stats ADD COLUMN IF NOT EXISTS punt_return_tds INTEGER;

-- One row per player, team and game, from the same counting rules (season
-- rows above sum these). /v1/stats/game serves it before 1999.
CREATE TABLE IF NOT EXISTS fact_historical_player_game_stats (
    game_id                 VARCHAR,
    season                  SMALLINT,
    week                    SMALLINT,
    season_type             VARCHAR,      -- REG or POST
    player_id               VARCHAR,      -- gsis_id; NULL when the name didn't match a roster
    player_name             VARCHAR,      -- as written in PFR's play-by-play
    position                VARCHAR,
    team                    VARCHAR,
    opponent                VARCHAR,
    completions             INTEGER,
    attempts                INTEGER,     -- incl. spikes and intentional grounding
    passing_yards           INTEGER,     -- gross
    passing_tds             INTEGER,
    passing_interceptions   INTEGER,
    sacks_suffered          INTEGER,
    sack_yards_lost         INTEGER,
    carries                 INTEGER,     -- incl. kneels and aborted snaps
    rushing_yards           INTEGER,
    rushing_tds             INTEGER,
    targets                 INTEGER,
    receptions              INTEGER,
    receiving_yards         INTEGER,
    receiving_tds           INTEGER,
    fumbles                 INTEGER,
    fumbles_lost            INTEGER,     -- recovered by the other team
    def_sacks               DOUBLE,      -- split sacks are 0.5 each
    def_sack_yards          DOUBLE,
    def_interceptions       INTEGER,
    def_interception_yards  INTEGER,
    def_interception_tds    INTEGER,     -- not in fact_player_season_stats
    def_fumbles_forced      INTEGER,
    fumble_recovery_own     INTEGER,
    fumble_recovery_opp     INTEGER,
    fumble_recovery_tds     INTEGER,
    fg_made                 INTEGER,
    fg_att                  INTEGER,
    fg_blocked              INTEGER,
    fg_long                 INTEGER,
    fg_made_0_19            INTEGER,
    fg_made_20_29           INTEGER,
    fg_made_30_39           INTEGER,
    fg_made_40_49           INTEGER,
    fg_made_50_59           INTEGER,
    fg_made_60_             INTEGER,
    fg_missed_0_19          INTEGER,
    fg_missed_20_29         INTEGER,
    fg_missed_30_39         INTEGER,
    fg_missed_40_49         INTEGER,
    fg_missed_50_59         INTEGER,
    fg_missed_60_           INTEGER,
    pat_made                INTEGER,
    pat_att                 INTEGER,
    punts                   INTEGER,     -- incl. blocked punts (0 yards)
    punt_yards              INTEGER,     -- gross
    punt_long               INTEGER,
    punts_blocked           INTEGER,     -- not in fact_player_season_stats
    kickoff_returns         INTEGER,
    kickoff_return_yards    INTEGER,
    kickoff_return_tds      INTEGER,
    punt_returns            INTEGER,
    punt_return_yards       INTEGER,
    punt_return_tds         INTEGER,
    source                  VARCHAR       -- 'pfr_pbp'
);

CREATE TABLE IF NOT EXISTS fact_historical_team_season_stats (
    season                  SMALLINT,
    season_type             VARCHAR,
    team                    VARCHAR,
    games                   SMALLINT,
    plays                   INTEGER,      -- pass + run plays
    attempts                INTEGER,
    completions             INTEGER,
    passing_yards           INTEGER,      -- gross
    sack_yards_lost         INTEGER,
    sacks_suffered          INTEGER,
    net_passing_yards       INTEGER,      -- gross - sack yards (PFR's team "passing yards")
    passing_tds             INTEGER,
    passing_interceptions   INTEGER,
    carries                 INTEGER,
    rushing_yards           INTEGER,
    rushing_tds             INTEGER,
    source                  VARCHAR,
    PRIMARY KEY (season, season_type, team)
);


-- ─────────────────────────────────────────────
-- Fact tables
-- ─────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS fact_plays (
    play_id             INTEGER,
    game_id             VARCHAR,
    season              SMALLINT,
    week                SMALLINT,
    game_date           DATE,
    quarter             SMALLINT,
    game_seconds_remaining INTEGER,
    half_seconds_remaining INTEGER,
    quarter_seconds_remaining INTEGER,
    down                SMALLINT,
    ydstogo             SMALLINT,
    yardline_100        SMALLINT,         -- yards from opponent end zone
    posteam             VARCHAR,
    defteam             VARCHAR,
    posteam_score       SMALLINT,
    defteam_score       SMALLINT,
    score_differential  SMALLINT,
    play_type           VARCHAR,          -- pass, run, punt, field_goal, kickoff, no_play, etc.
    yards_gained        SMALLINT,
    touchdown           BOOLEAN,
    turnover            BOOLEAN,
    penalty             BOOLEAN,
    penalty_yards       SMALLINT,
    first_down          BOOLEAN,
    ep                  FLOAT,            -- expected points
    epa                 FLOAT,            -- expected points added
    wp                  FLOAT,            -- win probability before
    wpa                 FLOAT,            -- win probability added
    vegas_wp            FLOAT,            -- win probability with the pregame spread
    vegas_wpa           FLOAT,
    air_epa             FLOAT,
    yac_epa             FLOAT,
    comp_air_epa        FLOAT,
    comp_yac_epa        FLOAT,
    qb_epa              FLOAT,
    xyac_epa            FLOAT,
    series              SMALLINT,
    series_success      BOOLEAN,
    drive               SMALLINT,
    sp                  BOOLEAN,          -- scoring play
    season_type         VARCHAR,          -- REG / POST
    home_team           VARCHAR,
    away_team           VARCHAR,
    clock               VARCHAR,          -- 'MM:SS' left in the quarter
    yardline_side       VARCHAR,          -- whose side of the field the ball is on
    home_score          SMALLINT,         -- running score after the play
    away_score          SMALLINT,
    description         VARCHAR,
    two_point_attempt   BOOLEAN,
    passer_player_id    VARCHAR,
    passer_player_name  VARCHAR,
    rusher_player_id    VARCHAR,
    rusher_player_name  VARCHAR,
    receiver_player_id  VARCHAR,
    receiver_player_name VARCHAR,
    interception_player_id VARCHAR,
    interception_player_name VARCHAR,
    sack_player_id      VARCHAR,
    sack_player_name    VARCHAR,
    kicker_player_id    VARCHAR,
    kicker_player_name  VARCHAR,
    punter_player_id    VARCHAR,
    punter_player_name  VARCHAR,
    returner_player_id  VARCHAR,
    returner_player_name VARCHAR,
    tackler_1_player_id VARCHAR,
    tackler_1_player_name VARCHAR,
    tackler_2_player_id VARCHAR,
    tackler_2_player_name VARCHAR,
    forced_fumble_player_id VARCHAR,
    forced_fumble_player_name VARCHAR,
    fumble_recovery_player_id VARCHAR,
    fumble_recovery_player_name VARCHAR,
    penalty_player_id   VARCHAR,
    penalty_player_name VARCHAR,
    PRIMARY KEY (game_id, play_id)
);
-- For databases created before these columns.
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS vegas_wp FLOAT;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS vegas_wpa FLOAT;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS season_type VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS home_team VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS away_team VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS clock VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS yardline_side VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS home_score SMALLINT;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS away_score SMALLINT;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS description VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS two_point_attempt BOOLEAN;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS passer_player_id VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS passer_player_name VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS rusher_player_id VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS rusher_player_name VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS receiver_player_id VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS receiver_player_name VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS interception_player_id VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS interception_player_name VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS sack_player_id VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS sack_player_name VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS kicker_player_id VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS kicker_player_name VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS punter_player_id VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS punter_player_name VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS returner_player_id VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS returner_player_name VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS tackler_1_player_id VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS tackler_1_player_name VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS tackler_2_player_id VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS tackler_2_player_name VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS forced_fumble_player_id VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS forced_fumble_player_name VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS fumble_recovery_player_id VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS fumble_recovery_player_name VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS penalty_player_id VARCHAR;
ALTER TABLE fact_plays ADD COLUMN IF NOT EXISTS penalty_player_name VARCHAR;

CREATE TABLE IF NOT EXISTS fact_pass_plays (
    game_id             VARCHAR,
    play_id             INTEGER,
    passer_player_id    VARCHAR,
    passer_player_name  VARCHAR,
    receiver_player_id  VARCHAR,
    receiver_player_name VARCHAR,
    pass_length         VARCHAR,          -- short/deep
    pass_location       VARCHAR,          -- left/middle/right
    air_yards           SMALLINT,
    yards_after_catch   SMALLINT,
    complete_pass       BOOLEAN,
    incomplete_pass     BOOLEAN,
    interception        BOOLEAN,
    sack                BOOLEAN,
    qb_hit              BOOLEAN,
    qb_scramble         BOOLEAN,
    pass_touchdown      BOOLEAN,
    cpoe                FLOAT,
    air_yards_epa       FLOAT,
    PRIMARY KEY (game_id, play_id),
);

CREATE TABLE IF NOT EXISTS fact_rush_plays (
    game_id             VARCHAR,
    play_id             INTEGER,
    rusher_player_id    VARCHAR,
    rusher_player_name  VARCHAR,
    run_location        VARCHAR,          -- left/middle/right
    run_gap             VARCHAR,          -- end/tackle/guard
    rush_touchdown      BOOLEAN,
    stuffed_run         BOOLEAN,
    PRIMARY KEY (game_id, play_id),
);

CREATE TABLE IF NOT EXISTS fact_kick_plays (
    game_id                 VARCHAR,
    play_id                 INTEGER,
    play_subtype            VARCHAR,       -- punt, field_goal, kickoff, extra_point
    kicker_player_id        VARCHAR,
    kicker_player_name      VARCHAR,
    kick_distance           SMALLINT,
    field_goal_result       VARCHAR,       -- made/missed/blocked
    field_goal_attempt      BOOLEAN,
    extra_point_result      VARCHAR,
    extra_point_attempt     BOOLEAN,
    punt_blocked            BOOLEAN,
    return_player_id        VARCHAR,
    return_player_name      VARCHAR,
    return_yards            SMALLINT,
    PRIMARY KEY (game_id, play_id),
);

CREATE TABLE IF NOT EXISTS fact_player_game_stats (
    game_id                 VARCHAR,
    player_id               VARCHAR,
    player_name             VARCHAR,
    recent_team             VARCHAR,
    season                  SMALLINT,
    week                    SMALLINT,
    season_type             VARCHAR,
    -- passing
    completions             SMALLINT,
    attempts                SMALLINT,
    passing_yards           SMALLINT,
    passing_tds             SMALLINT,
    interceptions           SMALLINT,
    sacks                   FLOAT,
    sack_yards              SMALLINT,
    sack_fumbles            SMALLINT,
    sack_fumbles_lost       SMALLINT,
    passing_air_yards       SMALLINT,
    passing_yards_after_catch SMALLINT,
    passing_first_downs     SMALLINT,
    passing_epa             FLOAT,
    passing_2pt_conversions SMALLINT,
    pacr                    FLOAT,
    dakota                  FLOAT,
    -- rushing
    carries                 SMALLINT,
    rushing_yards           SMALLINT,
    rushing_tds             SMALLINT,
    rushing_fumbles         SMALLINT,
    rushing_fumbles_lost    SMALLINT,
    rushing_first_downs     SMALLINT,
    rushing_epa             FLOAT,
    rushing_2pt_conversions SMALLINT,
    -- receiving
    receptions              SMALLINT,
    targets                 SMALLINT,
    receiving_yards         SMALLINT,
    receiving_tds           SMALLINT,
    receiving_fumbles       SMALLINT,
    receiving_fumbles_lost  SMALLINT,
    receiving_air_yards     SMALLINT,
    receiving_yards_after_catch SMALLINT,
    receiving_first_downs   SMALLINT,
    receiving_epa           FLOAT,
    receiving_2pt_conversions SMALLINT,
    racr                    FLOAT,
    target_share            FLOAT,
    air_yards_share         FLOAT,
    wopr                    FLOAT,
    special_teams_tds       SMALLINT,
    fantasy_points          FLOAT,
    fantasy_points_ppr      FLOAT,
    PRIMARY KEY (player_id, season, week, season_type)
);

CREATE TABLE IF NOT EXISTS fact_rosters (
    season          SMALLINT,
    team            VARCHAR,
    position        VARCHAR,
    depth_chart_position VARCHAR,
    jersey_number   SMALLINT,
    status          VARCHAR,
    player_name     VARCHAR,
    player_id       VARCHAR,
    birth_date      DATE,
    height          VARCHAR,
    weight          SMALLINT,
    college         VARCHAR,
    years_exp       SMALLINT,
    entry_year      SMALLINT,
    rookie_year     SMALLINT,
    draft_club      VARCHAR,
    draft_number    SMALLINT,
    PRIMARY KEY (season, team, player_id)
);

-- Reference tables (enrichment, not time-series facts)

CREATE TABLE IF NOT EXISTS ref_draft_picks (
    season          SMALLINT,
    round           SMALLINT,
    pick            SMALLINT,
    team            VARCHAR,
    player_name     VARCHAR,
    gsis_id         VARCHAR,
    pfr_player_id   VARCHAR,
    position        VARCHAR,
    category        VARCHAR,
    side            VARCHAR,
    college         VARCHAR,
    PRIMARY KEY (season, round, pick)
);

CREATE TABLE IF NOT EXISTS ref_combine (
    season          SMALLINT,
    player_name     VARCHAR,
    player_id       VARCHAR,
    pos             VARCHAR,
    school          VARCHAR,
    ht              VARCHAR,
    wt              SMALLINT,
    forty           FLOAT,
    bench           SMALLINT,
    vertical        FLOAT,
    broad_jump      SMALLINT,
    cone            FLOAT,
    shuttle         FLOAT,
    draft_year      SMALLINT,
    draft_round     SMALLINT,
    draft_pick      SMALLINT,
    draft_ovr       SMALLINT,
    PRIMARY KEY (season, player_name)
);

CREATE TABLE IF NOT EXISTS ref_contracts (
    player_name         VARCHAR,
    player_id           VARCHAR,
    team                VARCHAR,
    position            VARCHAR,
    year_signed         SMALLINT,
    years               SMALLINT,
    value               BIGINT,
    apy                 BIGINT,
    guaranteed          BIGINT,
    apy_cap_pct         FLOAT,
    inflated_value      BIGINT,
    inflated_apy        BIGINT,
    inflated_guaranteed BIGINT
);

CREATE TABLE IF NOT EXISTS fact_snap_counts (
    game_id         VARCHAR,
    pfr_game_id     VARCHAR,
    season          SMALLINT,
    game_type       VARCHAR,
    week            SMALLINT,
    player          VARCHAR,
    pfr_player_id   VARCHAR,
    position        VARCHAR,
    team            VARCHAR,
    opponent        VARCHAR,
    offense_snaps   SMALLINT,
    offense_pct     FLOAT,
    defense_snaps   SMALLINT,
    defense_pct     FLOAT,
    st_snaps        SMALLINT,
    st_pct          FLOAT,
    PRIMARY KEY (game_id, pfr_player_id)
);

CREATE TABLE IF NOT EXISTS fact_depth_charts (
    season          SMALLINT,
    club_code       VARCHAR,
    week            SMALLINT,
    game_type       VARCHAR,
    gsis_id         VARCHAR,
    full_name       VARCHAR,
    position        VARCHAR,
    depth_team      SMALLINT,
    depth_position  VARCHAR,
    last_name       VARCHAR,
    first_name      VARCHAR,
    jersey_number   SMALLINT,
    PRIMARY KEY (season, week, club_code, gsis_id, position)
);

CREATE TABLE IF NOT EXISTS fact_injuries (
    season                  SMALLINT,
    game_type               VARCHAR,
    team                    VARCHAR,
    week                    SMALLINT,
    gsis_id                 VARCHAR,
    position                VARCHAR,
    full_name               VARCHAR,
    report_primary_injury   VARCHAR,
    report_secondary_injury VARCHAR,
    report_status           VARCHAR,
    practice_primary_injury VARCHAR,
    practice_secondary_injury VARCHAR,
    practice_status         VARCHAR,
    date_modified           TIMESTAMP,
    PRIMARY KEY (season, week, team, gsis_id)
);

CREATE TABLE IF NOT EXISTS fact_weekly_rosters (
    season          SMALLINT,
    team            VARCHAR,
    week            SMALLINT,
    position        VARCHAR,
    depth_chart_position VARCHAR,
    jersey_number   SMALLINT,
    status          VARCHAR,
    full_name       VARCHAR,
    gsis_id         VARCHAR,
    years_exp       SMALLINT,
    entry_year      SMALLINT,
    rookie_year     SMALLINT,
    draft_club      VARCHAR,
    draft_number    SMALLINT,
    PRIMARY KEY (season, week, team, gsis_id)
);

CREATE TABLE IF NOT EXISTS ref_officials (
    season          SMALLINT,
    game_id         VARCHAR,
    official_id     VARCHAR,
    official_name   VARCHAR,
    position        VARCHAR,
    jersey_number   SMALLINT,
    PRIMARY KEY (game_id, official_id)
);
ALTER TABLE ref_officials ADD COLUMN IF NOT EXISTS season_type VARCHAR;
ALTER TABLE ref_officials ADD COLUMN IF NOT EXISTS week SMALLINT;

-- ─────────────────────────────────────────────
-- Pro Football Hall of Fame (profootballhof.com)
-- ─────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS ref_hof_enshrinees (
    hof_slug        VARCHAR PRIMARY KEY,    -- profootballhof.com/players/<hof_slug>
    hof_id          INTEGER,
    full_name       VARCHAR,
    first_name      VARCHAR,
    last_name       VARCHAR,
    class_year      SMALLINT,               -- year enshrined
    category        VARCHAR,                -- player / coach / contributor
    position        VARCHAR,                -- primary position as the Hall abbreviates it (QB, T, DE, HC, ...)
    position_name   VARCHAR,
    teams           VARCHAR[],              -- full team names as the Hall lists them
    primary_team    VARCHAR,
    jersey_numbers  VARCHAR[],
    colleges        VARCHAR[],
    height          SMALLINT,               -- inches
    weight          SMALLINT,               -- pounds
    birth_city      VARCHAR,
    birth_state     VARCHAR,
    deceased        BOOLEAN,
    draft_year      SMALLINT,
    draft_round     SMALLINT,
    draft_pick      SMALLINT,
    draft_team      VARCHAR,
    times_finalist  SMALLINT,               -- years as a finalist (finalists are listed from 1971)
    first_finalist_year SMALLINT,
    url             VARCHAR,
    gsis_id         VARCHAR                 -- players whose careers reach dim_players (1974+)
);

CREATE TABLE IF NOT EXISTS ref_hof_finalists (
    class_year      SMALLINT,               -- the class voted on
    name            VARCHAR,
    category        VARCHAR,                -- modern / senior / contributor / coach / coach_contributor
    finalist_number SMALLINT,               -- 1 = first time as a finalist
    elected         BOOLEAN,
    hof_slug        VARCHAR,                -- the enshrinee he became, elected that year or later
    gsis_id         VARCHAR,
    PRIMARY KEY (class_year, name, category)
);

CREATE TABLE IF NOT EXISTS ref_trades (
    trade_id        INTEGER,
    season          SMALLINT,
    trade_date      DATE,
    gave            VARCHAR,
    received        VARCHAR,
    pfr_id          VARCHAR,
    pfr_name        VARCHAR,
    pick_season     SMALLINT,
    pick_round      SMALLINT,
    pick_number     SMALLINT,
    conditional     BOOLEAN
);
-- Appended after the original columns so it lines up with the loader's
-- INSERT INTO ... SELECT, which maps positionally and selects gsis_id last.
ALTER TABLE ref_trades ADD COLUMN IF NOT EXISTS gsis_id VARCHAR;

CREATE TABLE IF NOT EXISTS ref_team_stats (
    season              SMALLINT,
    team                VARCHAR,
    season_type         VARCHAR,
    games               SMALLINT,
    -- passing
    completions         INTEGER,
    attempts            INTEGER,
    passing_yards       INTEGER,
    passing_tds         SMALLINT,
    passing_interceptions SMALLINT,
    sacks_suffered      SMALLINT,
    sack_yards_lost     INTEGER,
    sack_fumbles        SMALLINT,
    sack_fumbles_lost   SMALLINT,
    passing_air_yards   INTEGER,
    passing_yards_after_catch INTEGER,
    passing_first_downs SMALLINT,
    passing_epa         FLOAT,
    passing_2pt_conversions SMALLINT,
    -- rushing
    carries             INTEGER,
    rushing_yards       INTEGER,
    rushing_tds         SMALLINT,
    rushing_fumbles     SMALLINT,
    rushing_fumbles_lost SMALLINT,
    rushing_first_downs SMALLINT,
    rushing_epa         FLOAT,
    rushing_2pt_conversions SMALLINT,
    -- receiving
    receptions          INTEGER,
    targets             INTEGER,
    receiving_yards     INTEGER,
    receiving_tds       SMALLINT,
    receiving_fumbles   SMALLINT,
    receiving_fumbles_lost SMALLINT,
    receiving_air_yards INTEGER,
    receiving_yards_after_catch INTEGER,
    receiving_first_downs SMALLINT,
    receiving_epa       FLOAT,
    receiving_2pt_conversions SMALLINT,
    special_teams_tds   SMALLINT,
    -- defense
    def_tackles_solo    INTEGER,
    def_tackles_with_assist INTEGER,
    def_tackle_assists  INTEGER,
    def_tackles_for_loss INTEGER,
    def_tackles_for_loss_yards INTEGER,
    def_fumbles_forced  SMALLINT,
    def_sacks           FLOAT,
    def_sack_yards      FLOAT,
    def_qb_hits         SMALLINT,
    def_interceptions   SMALLINT,
    def_interception_yards INTEGER,
    def_pass_defended   SMALLINT,
    def_tds             SMALLINT,
    def_fumbles         SMALLINT,
    def_safeties        SMALLINT,
    -- misc / fumbles / penalties
    misc_yards          INTEGER,
    fumble_recovery_own SMALLINT,
    fumble_recovery_yards_own INTEGER,
    fumble_recovery_opp SMALLINT,
    fumble_recovery_yards_opp INTEGER,
    fumble_recovery_tds SMALLINT,
    penalties           SMALLINT,
    penalty_yards       INTEGER,
    timeouts            SMALLINT,
    -- returns
    punt_returns        SMALLINT,
    punt_return_yards   INTEGER,
    kickoff_returns     SMALLINT,
    kickoff_return_yards INTEGER,
    -- kicking
    fg_made             SMALLINT,
    fg_att              SMALLINT,
    fg_missed           SMALLINT,
    fg_blocked          SMALLINT,
    fg_long             SMALLINT,
    fg_pct              FLOAT,
    fg_made_0_19        SMALLINT,
    fg_made_20_29       SMALLINT,
    fg_made_30_39       SMALLINT,
    fg_made_40_49       SMALLINT,
    fg_made_50_59       SMALLINT,
    fg_made_60_         SMALLINT,
    fg_missed_0_19      SMALLINT,
    fg_missed_20_29     SMALLINT,
    fg_missed_30_39     SMALLINT,
    fg_missed_40_49     SMALLINT,
    fg_missed_50_59     SMALLINT,
    fg_missed_60_       SMALLINT,
    fg_made_list        VARCHAR,
    fg_missed_list      VARCHAR,
    fg_blocked_list     VARCHAR,
    fg_made_distance    INTEGER,
    fg_missed_distance  INTEGER,
    fg_blocked_distance INTEGER,
    pat_made            SMALLINT,
    pat_att             SMALLINT,
    pat_missed          SMALLINT,
    pat_blocked         SMALLINT,
    pat_pct             FLOAT,
    gwfg_made           SMALLINT,
    gwfg_att            SMALLINT,
    gwfg_missed         SMALLINT,
    gwfg_blocked        SMALLINT,
    PRIMARY KEY (season, team, season_type)
);

CREATE TABLE IF NOT EXISTS fact_pbp_participation (
    game_id             VARCHAR,    -- nflverse game_id, joins to fact_plays.game_id
    play_id             INTEGER,    -- joins to fact_plays.play_id
    possession_team     VARCHAR,
    offense_formation   VARCHAR,
    offense_personnel   VARCHAR,
    defense_personnel   VARCHAR,
    defenders_in_box    SMALLINT,
    number_of_pass_rushers SMALLINT,
    n_offense           SMALLINT,
    n_defense           SMALLINT,
    offense_players     VARCHAR,    -- space-separated gsis_ids
    defense_players     VARCHAR,    -- space-separated gsis_ids
    ngs_air_yards       FLOAT,
    time_to_throw       FLOAT,
    was_pressure        BOOLEAN,
    route                VARCHAR,
    defense_man_zone_type VARCHAR,
    defense_coverage_type VARCHAR,
    PRIMARY KEY (game_id, play_id)
);

CREATE TABLE IF NOT EXISTS fact_ftn_charting (
    game_id             VARCHAR,    -- nflverse game_id, joins to fact_plays.game_id
    play_id             INTEGER,    -- nflverse play_id, joins to fact_plays.play_id
    ftn_game_id         INTEGER,
    ftn_play_id         INTEGER,
    season              SMALLINT,
    week                SMALLINT,
    starting_hash       VARCHAR,
    qb_location         VARCHAR,
    n_offense_backfield SMALLINT,
    n_defense_box       SMALLINT,
    n_blitzers          SMALLINT,
    n_pass_rushers      SMALLINT,
    is_no_huddle        BOOLEAN,
    is_motion           BOOLEAN,
    is_play_action      BOOLEAN,
    is_screen_pass      BOOLEAN,
    is_rpo              BOOLEAN,
    is_trick_play       BOOLEAN,
    is_qb_sneak         BOOLEAN,
    is_qb_out_of_pocket BOOLEAN,
    is_qb_fault_sack    BOOLEAN,
    is_throw_away       BOOLEAN,
    is_catchable_ball   BOOLEAN,
    is_contested_ball   BOOLEAN,
    is_created_reception BOOLEAN,
    is_drop             BOOLEAN,
    is_interception_worthy BOOLEAN,
    read_thrown         VARCHAR,
    PRIMARY KEY (game_id, play_id)
);

CREATE TABLE IF NOT EXISTS ref_pfr_rosters (
    season              SMALLINT,
    pfr_team            VARCHAR,    -- PFR team code
    nfl_team            VARCHAR,    -- nflverse team abbr
    pfr_player_id       VARCHAR,
    player              VARCHAR,
    jersey_number       SMALLINT,
    age                 SMALLINT,
    position            VARCHAR,
    games               SMALLINT,
    games_started       SMALLINT,
    weight              SMALLINT,
    height              VARCHAR,
    college             VARCHAR,
    birth_date          VARCHAR,
    years_exp           VARCHAR,
    approximate_value   SMALLINT,
    drafted_tm_rnd_yr   VARCHAR,
    salary              VARCHAR,
    PRIMARY KEY (season, pfr_player_id)
);

CREATE TABLE IF NOT EXISTS ref_pfr_adv_pass (
    season              SMALLINT,
    pfr_id              VARCHAR,
    player              VARCHAR,
    team                VARCHAR,
    pass_attempts       SMALLINT,
    throwaways          SMALLINT,
    spikes              SMALLINT,
    drops               SMALLINT,
    drop_pct            FLOAT,
    bad_throws          SMALLINT,
    bad_throw_pct       FLOAT,
    on_tgt_throws       SMALLINT,
    on_tgt_pct          FLOAT,
    pocket_time         FLOAT,
    times_blitzed       SMALLINT,
    times_hurried       SMALLINT,
    times_hit           SMALLINT,
    times_pressured     SMALLINT,
    pressure_pct        FLOAT,
    batted_balls        SMALLINT,
    scrambles           SMALLINT,
    scramble_yards_per_attempt FLOAT,
    intended_air_yards  INTEGER,
    intended_air_yards_per_pass_attempt FLOAT,
    completed_air_yards INTEGER,
    completed_air_yards_per_completion FLOAT,
    completed_air_yards_per_pass_attempt FLOAT,
    pass_yards_after_catch INTEGER,
    pass_yards_after_catch_per_completion FLOAT,
    rpo_plays           SMALLINT,
    rpo_yards           INTEGER,
    rpo_pass_att        SMALLINT,
    rpo_pass_yards      INTEGER,
    rpo_rush_att        SMALLINT,
    rpo_rush_yards      INTEGER,
    pa_pass_att         SMALLINT,
    pa_pass_yards       INTEGER,
    PRIMARY KEY (season, pfr_id)
);

CREATE TABLE IF NOT EXISTS ref_pfr_adv_rush (
    season              SMALLINT,
    pfr_id              VARCHAR,
    player              VARCHAR,
    team                VARCHAR,
    age                 SMALLINT,
    position            VARCHAR,
    games               SMALLINT,
    games_started       SMALLINT,
    attempts            INTEGER,
    yards               INTEGER,
    tds                 SMALLINT,
    first_downs         SMALLINT,
    yards_before_contact INTEGER,
    yards_before_contact_per_att FLOAT,
    yards_after_contact INTEGER,
    yards_after_contact_per_att FLOAT,
    broken_tackles      SMALLINT,
    attempts_per_broken_tackle FLOAT,
    loaded_at           DATE,
    PRIMARY KEY (season, pfr_id)
);

CREATE TABLE IF NOT EXISTS ref_pfr_adv_rec (
    season              SMALLINT,
    pfr_id              VARCHAR,
    player              VARCHAR,
    team                VARCHAR,
    age                 SMALLINT,
    position            VARCHAR,
    games               SMALLINT,
    games_started       SMALLINT,
    targets             INTEGER,
    receptions          INTEGER,
    yards               INTEGER,
    tds                 SMALLINT,
    first_downs         SMALLINT,
    yards_before_catch  INTEGER,
    yards_before_catch_per_rec FLOAT,
    yards_after_catch   INTEGER,
    yards_after_catch_per_rec FLOAT,
    avg_depth_of_target FLOAT,
    broken_tackles      SMALLINT,
    receptions_per_broken_tackle FLOAT,
    drops               SMALLINT,
    drop_pct            FLOAT,
    interceptions_when_targeted SMALLINT,
    passer_rating_when_targeted FLOAT,
    loaded_at           DATE,
    PRIMARY KEY (season, pfr_id)
);

CREATE TABLE IF NOT EXISTS ref_pfr_adv_def (
    season              SMALLINT,
    pfr_id              VARCHAR,
    player              VARCHAR,
    team                VARCHAR,
    age                 SMALLINT,
    position            VARCHAR,
    games               SMALLINT,
    games_started       SMALLINT,
    interceptions       SMALLINT,
    targets             INTEGER,
    completions_allowed INTEGER,
    completion_pct_allowed FLOAT,
    yards_allowed       INTEGER,
    yards_per_completion_allowed FLOAT,
    yards_per_target_allowed FLOAT,
    tds_allowed         SMALLINT,
    passer_rating_allowed FLOAT,
    avg_depth_of_target_allowed FLOAT,
    air_yards_allowed   INTEGER,
    yards_after_catch_allowed INTEGER,
    blitzes             SMALLINT,
    hurries             SMALLINT,
    qb_knockdowns       SMALLINT,
    sacks               FLOAT,
    pressures           SMALLINT,
    combined_tackles    SMALLINT,
    missed_tackles      SMALLINT,
    missed_tackle_pct   FLOAT,
    batted_passes       SMALLINT,
    loaded_at           DATE,
    PRIMARY KEY (season, pfr_id)
);

CREATE TABLE IF NOT EXISTS fact_ngs_passing (
    season              SMALLINT,
    season_type         VARCHAR,
    week                SMALLINT,       -- 0 = season total
    player_gsis_id      VARCHAR,
    player_display_name VARCHAR,
    player_first_name   VARCHAR,
    player_last_name    VARCHAR,
    player_short_name   VARCHAR,
    player_jersey_number SMALLINT,
    player_position     VARCHAR,
    team_abbr           VARCHAR,
    attempts            SMALLINT,
    completions         SMALLINT,
    pass_yards          INTEGER,
    pass_touchdowns     SMALLINT,
    interceptions       SMALLINT,
    passer_rating       FLOAT,
    completion_percentage FLOAT,
    expected_completion_percentage FLOAT,
    completion_percentage_above_expectation FLOAT,
    avg_time_to_throw   FLOAT,
    avg_completed_air_yards FLOAT,
    avg_intended_air_yards FLOAT,
    avg_air_yards_differential FLOAT,
    avg_air_yards_to_sticks FLOAT,
    avg_air_distance    FLOAT,
    max_air_distance    FLOAT,
    max_completed_air_distance FLOAT,
    aggressiveness      FLOAT,
    PRIMARY KEY (season, season_type, week, player_gsis_id)
);

CREATE TABLE IF NOT EXISTS fact_ngs_receiving (
    season              SMALLINT,
    season_type         VARCHAR,
    week                SMALLINT,       -- 0 = season total
    player_gsis_id      VARCHAR,
    player_display_name VARCHAR,
    player_first_name   VARCHAR,
    player_last_name    VARCHAR,
    player_short_name   VARCHAR,
    player_jersey_number SMALLINT,
    player_position     VARCHAR,
    team_abbr           VARCHAR,
    targets             SMALLINT,
    receptions          SMALLINT,
    yards               INTEGER,
    rec_touchdowns      SMALLINT,
    catch_percentage    FLOAT,
    avg_cushion         FLOAT,
    avg_separation      FLOAT,
    avg_intended_air_yards FLOAT,
    percent_share_of_intended_air_yards FLOAT,
    avg_yac             FLOAT,
    avg_expected_yac    FLOAT,
    avg_yac_above_expectation FLOAT,
    PRIMARY KEY (season, season_type, week, player_gsis_id)
);

CREATE TABLE IF NOT EXISTS fact_ngs_rushing (
    season              SMALLINT,
    season_type         VARCHAR,
    week                SMALLINT,       -- 0 = season total
    player_gsis_id      VARCHAR,
    player_display_name VARCHAR,
    player_first_name   VARCHAR,
    player_last_name    VARCHAR,
    player_short_name   VARCHAR,
    player_jersey_number SMALLINT,
    player_position     VARCHAR,
    team_abbr           VARCHAR,
    rush_attempts       SMALLINT,
    rush_yards          INTEGER,
    rush_touchdowns     SMALLINT,
    avg_rush_yards      FLOAT,
    efficiency          FLOAT,
    percent_attempts_gte_eight_defenders FLOAT,
    avg_time_to_los     FLOAT,
    expected_rush_yards FLOAT,
    rush_yards_over_expected FLOAT,
    rush_yards_over_expected_per_att FLOAT,
    rush_pct_over_expected FLOAT,
    PRIMARY KEY (season, season_type, week, player_gsis_id)
);

CREATE TABLE IF NOT EXISTS fact_player_season_stats (
    player_id           VARCHAR,
    player_name         VARCHAR,
    player_display_name VARCHAR,
    position            VARCHAR,
    position_group      VARCHAR,
    headshot_url        VARCHAR,
    season              SMALLINT,
    season_type         VARCHAR,
    recent_team         VARCHAR,
    games               SMALLINT,
    -- passing
    completions         INTEGER,
    attempts            INTEGER,
    passing_yards       INTEGER,
    passing_tds         SMALLINT,
    passing_interceptions SMALLINT,
    sacks_suffered      SMALLINT,
    sack_yards_lost     INTEGER,
    sack_fumbles        SMALLINT,
    sack_fumbles_lost   SMALLINT,
    passing_air_yards   INTEGER,
    passing_yards_after_catch INTEGER,
    passing_first_downs SMALLINT,
    passing_epa         FLOAT,
    passing_2pt_conversions SMALLINT,
    pacr                FLOAT,
    -- rushing
    carries             INTEGER,
    rushing_yards       INTEGER,
    rushing_tds         SMALLINT,
    rushing_fumbles     SMALLINT,
    rushing_fumbles_lost SMALLINT,
    rushing_first_downs SMALLINT,
    rushing_epa         FLOAT,
    rushing_2pt_conversions SMALLINT,
    -- receiving
    receptions          INTEGER,
    targets             INTEGER,
    receiving_yards     INTEGER,
    receiving_tds       SMALLINT,
    receiving_fumbles   SMALLINT,
    receiving_fumbles_lost SMALLINT,
    receiving_air_yards INTEGER,
    receiving_yards_after_catch INTEGER,
    receiving_first_downs SMALLINT,
    receiving_epa       FLOAT,
    receiving_2pt_conversions SMALLINT,
    racr                FLOAT,
    target_share        FLOAT,
    air_yards_share     FLOAT,
    wopr                FLOAT,
    special_teams_tds   SMALLINT,
    -- defense
    def_tackles_solo    INTEGER,
    def_tackles_with_assist INTEGER,
    def_tackle_assists  INTEGER,
    def_tackles_for_loss INTEGER,
    def_tackles_for_loss_yards INTEGER,
    def_fumbles_forced  SMALLINT,
    def_sacks           FLOAT,
    def_sack_yards      FLOAT,
    def_qb_hits         SMALLINT,
    def_interceptions   SMALLINT,
    def_interception_yards INTEGER,
    def_pass_defended   SMALLINT,
    def_tds             SMALLINT,
    def_fumbles         SMALLINT,
    def_safeties        SMALLINT,
    -- misc / fumbles / penalties
    misc_yards          INTEGER,
    fumble_recovery_own SMALLINT,
    fumble_recovery_yards_own INTEGER,
    fumble_recovery_opp SMALLINT,
    fumble_recovery_yards_opp INTEGER,
    fumble_recovery_tds SMALLINT,
    penalties           SMALLINT,
    penalty_yards       INTEGER,
    -- returns
    punt_returns        SMALLINT,
    punt_return_yards   INTEGER,
    kickoff_returns     SMALLINT,
    kickoff_return_yards INTEGER,
    -- kicking
    fg_made             SMALLINT,
    fg_att              SMALLINT,
    fg_missed           SMALLINT,
    fg_blocked          SMALLINT,
    fg_long             SMALLINT,
    fg_pct              FLOAT,
    fg_made_0_19        SMALLINT,
    fg_made_20_29       SMALLINT,
    fg_made_30_39       SMALLINT,
    fg_made_40_49       SMALLINT,
    fg_made_50_59       SMALLINT,
    fg_made_60_         SMALLINT,
    fg_missed_0_19      SMALLINT,
    fg_missed_20_29     SMALLINT,
    fg_missed_30_39     SMALLINT,
    fg_missed_40_49     SMALLINT,
    fg_missed_50_59     SMALLINT,
    fg_missed_60_       SMALLINT,
    fg_made_list        VARCHAR,
    fg_missed_list      VARCHAR,
    fg_blocked_list     VARCHAR,
    fg_made_distance    INTEGER,
    fg_missed_distance  INTEGER,
    fg_blocked_distance INTEGER,
    pat_made            SMALLINT,
    pat_att             SMALLINT,
    pat_missed          SMALLINT,
    pat_blocked         SMALLINT,
    pat_pct             FLOAT,
    gwfg_made           SMALLINT,
    gwfg_att            SMALLINT,
    gwfg_missed         SMALLINT,
    gwfg_blocked        SMALLINT,
    fantasy_points      FLOAT,
    fantasy_points_ppr  FLOAT,
    PRIMARY KEY (player_id, season, season_type)
);

CREATE TABLE IF NOT EXISTS ref_qbr_season (
    season          SMALLINT,
    season_type     VARCHAR,        -- Regular | Playoffs
    game_week       VARCHAR,        -- 'Season Total'
    team_abb        VARCHAR,
    team            VARCHAR,
    player_id       VARCHAR,        -- ESPN player id
    name_display    VARCHAR,
    name_first      VARCHAR,
    name_last       VARCHAR,
    name_short      VARCHAR,
    headshot_href   VARCHAR,
    qbr_rank        SMALLINT,
    qbr_total       FLOAT,
    qbr_raw         FLOAT,
    pts_added       FLOAT,
    qb_plays        SMALLINT,
    epa_total       FLOAT,
    epa_pass        FLOAT,
    epa_run         FLOAT,
    epa_sack        FLOAT,
    exp_sack        FLOAT,
    penalty         FLOAT,
    qualified       BOOLEAN,
    PRIMARY KEY (season, season_type, game_week, player_id)
);

CREATE TABLE IF NOT EXISTS ref_qbr_week (
    season          SMALLINT,
    season_type     VARCHAR,        -- Regular | Playoffs
    game_id         VARCHAR,        -- ESPN game id
    week_num        SMALLINT,
    week_text       VARCHAR,
    team_abb        VARCHAR,
    team            VARCHAR,
    opp_abb         VARCHAR,
    opp_team        VARCHAR,
    opp_name        VARCHAR,
    player_id       VARCHAR,        -- ESPN player id
    name_display    VARCHAR,
    name_first      VARCHAR,
    name_last       VARCHAR,
    name_short      VARCHAR,
    headshot_href   VARCHAR,
    qbr_rank        SMALLINT,
    qbr_total       FLOAT,
    qbr_raw         FLOAT,
    pts_added       FLOAT,
    qb_plays        SMALLINT,
    epa_total       FLOAT,
    epa_pass        FLOAT,
    epa_run         FLOAT,
    epa_sack        FLOAT,
    exp_sack        FLOAT,
    penalty         FLOAT,
    qualified       BOOLEAN,
    PRIMARY KEY (game_id, player_id)
);

-- ─────────────────────────────────────────────
-- FiveThirtyEight Elo / QB-Elo ratings, 1920-2022
-- ─────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS ref_team_elo (
    date            DATE,
    season          SMALLINT,
    neutral         BOOLEAN,
    playoff         VARCHAR,        -- round code if a playoff game: w/d/c/s
    team1           VARCHAR,        -- 538 abbreviation, home team
    team2           VARCHAR,        -- 538 abbreviation, away team
    team1_norm      VARCHAR,        -- normalized to canonical nflverse abbr where possible
    team2_norm      VARCHAR,
    elo1_pre        FLOAT,
    elo2_pre        FLOAT,
    elo_prob1       FLOAT,
    elo_prob2       FLOAT,
    elo1_post       FLOAT,
    elo2_post       FLOAT,
    qbelo1_pre      FLOAT,
    qbelo2_pre      FLOAT,
    qb1             VARCHAR,
    qb2             VARCHAR,
    qb1_value_pre   FLOAT,
    qb2_value_pre   FLOAT,
    qb1_adj         FLOAT,
    qb2_adj         FLOAT,
    qbelo_prob1     FLOAT,
    qbelo_prob2     FLOAT,
    qb1_game_value  FLOAT,
    qb2_game_value  FLOAT,
    qb1_value_post  FLOAT,
    qb2_value_post  FLOAT,
    qbelo1_post     FLOAT,
    qbelo2_post     FLOAT,
    score1          SMALLINT,
    score2          SMALLINT,
    quality         SMALLINT,
    importance      SMALLINT,
    total_rating    SMALLINT,
    PRIMARY KEY (date, team1, team2)
);

-- ─────────────────────────────────────────────
-- Name resolution lookup table
-- ─────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS name_resolution (
    raw_name            VARCHAR,
    source              VARCHAR,    -- e.g. 'fact_pass_plays.passer_player_name'
    resolved_gsis_id    VARCHAR,
    canonical_name      VARCHAR,    -- dim_players.display_name
    confidence          FLOAT,      -- 1.0 = exact ID anchor, <1.0 = fuzzy
    method              VARCHAR,    -- id_anchor | fuzzy | fuzzy_review | manual | rejected
    PRIMARY KEY (raw_name, source)
);

-- ─────────────────────────────────────────────
-- Views: play tables with canonical names
-- ─────────────────────────────────────────────

CREATE OR REPLACE VIEW v_pass_plays AS
SELECT
    pp.*,
    COALESCE(nr_p.canonical_name, pp.passer_player_name)   AS canonical_passer_name,
    COALESCE(nr_r.canonical_name, pp.receiver_player_name) AS canonical_receiver_name
FROM fact_pass_plays pp
LEFT JOIN name_resolution nr_p
    ON pp.passer_player_name = nr_p.raw_name
   AND nr_p.source = 'fact_pass_plays.passer_player_name'
   AND nr_p.method != 'rejected'
LEFT JOIN name_resolution nr_r
    ON pp.receiver_player_name = nr_r.raw_name
   AND nr_r.source = 'fact_pass_plays.receiver_player_name'
   AND nr_r.method != 'rejected';

CREATE OR REPLACE VIEW v_rush_plays AS
SELECT
    rp.*,
    COALESCE(nr.canonical_name, rp.rusher_player_name) AS canonical_rusher_name
FROM fact_rush_plays rp
LEFT JOIN name_resolution nr
    ON rp.rusher_player_name = nr.raw_name
   AND nr.source = 'fact_rush_plays.rusher_player_name'
   AND nr.method != 'rejected';

CREATE OR REPLACE VIEW v_kick_plays AS
SELECT
    kp.*,
    COALESCE(nr_k.canonical_name, kp.kicker_player_name) AS canonical_kicker_name,
    COALESCE(nr_r.canonical_name, kp.return_player_name) AS canonical_return_name
FROM fact_kick_plays kp
LEFT JOIN name_resolution nr_k
    ON kp.kicker_player_name = nr_k.raw_name
   AND nr_k.source = 'fact_kick_plays.kicker_player_name'
   AND nr_k.method != 'rejected'
LEFT JOIN name_resolution nr_r
    ON kp.return_player_name = nr_r.raw_name
   AND nr_r.source = 'fact_kick_plays.return_player_name'
   AND nr_r.method != 'rejected';

-- ─────────────────────────────────────────────
-- Every play, 1999+ (nflverse) and pre-1999 (PFR), in one shape
-- ─────────────────────────────────────────────

-- Columns use fact_plays' names; (game_id, play_id) is the key in both eras
-- (play_id = play_seq before 1999). Fields one source lacks are NULL: no air
-- yards or series before 1999; ep/epa there are PFR's expected points and
-- wp/vegas_wp our model's (source = 'pfr'), not nflfastR's. Team codes follow each
-- table: current codes from 1999, codes of the time before.
CREATE OR REPLACE VIEW v_plays AS
SELECT 'nflverse' AS source, game_id, play_id, season, season_type, week, game_date, home_team, away_team,
    posteam, defteam, drive, quarter, clock, game_seconds_remaining, half_seconds_remaining,
    down, ydstogo, yardline_side, yardline_100, home_score, away_score, posteam_score, defteam_score,
    play_type, description, yards_gained, touchdown, two_point_attempt, ep, epa,
    passer_player_id, passer_player_name,
    rusher_player_id, rusher_player_name,
    receiver_player_id, receiver_player_name,
    interception_player_id, interception_player_name,
    sack_player_id, sack_player_name,
    kicker_player_id, kicker_player_name,
    punter_player_id, punter_player_name,
    returner_player_id, returner_player_name,
    tackler_1_player_id, tackler_1_player_name,
    tackler_2_player_id, tackler_2_player_name,
    forced_fumble_player_id, forced_fumble_player_name,
    fumble_recovery_player_id, fumble_recovery_player_name,
    penalty_player_id, penalty_player_name,
    quarter_seconds_remaining, score_differential, turnover, penalty, penalty_yards, first_down,
    wp, wpa, vegas_wp, vegas_wpa,
    air_epa, yac_epa, comp_air_epa, comp_yac_epa, qb_epa, xyac_epa, series, series_success, sp,
    NULL::VARCHAR AS game_type, NULL::SMALLINT AS yardline, NULL::VARCHAR AS location_raw,
    NULL::DOUBLE AS exp_pts_after, NULL::VARCHAR AS boxscore_url
FROM fact_plays
UNION ALL
SELECT 'pfr', h.game_id, h.play_seq, h.season, CASE WHEN h.game_type = 'REG' THEN 'REG' ELSE 'POST' END,
    h.week, g.gameday, h.home_team, h.away_team,
    h.posteam, h.defteam, h.drive, h.quarter, h.clock, h.game_seconds_remaining, h.half_seconds_remaining,
    h.down, h.ydstogo, h.yardline_side, h.yardline_100, h.home_score, h.away_score, h.posteam_score, h.defteam_score,
    h.play_type, h.description, h.yards_gained, h.touchdown, h.two_point_attempt,
    h.exp_pts_before, h.exp_pts_after - h.exp_pts_before,
    h.passer_id AS passer_player_id, h.passer AS passer_player_name,
    h.rusher_id AS rusher_player_id, h.rusher AS rusher_player_name,
    h.receiver_id AS receiver_player_id, h.receiver AS receiver_player_name,
    h.interceptor_id AS interception_player_id, h.interceptor AS interception_player_name,
    h.sacker_id AS sack_player_id, h.sacker AS sack_player_name,
    h.kicker_id AS kicker_player_id, h.kicker AS kicker_player_name,
    h.punter_id AS punter_player_id, h.punter AS punter_player_name,
    h.returner_id AS returner_player_id, h.returner AS returner_player_name,
    h.tackler_1_id AS tackler_1_player_id, h.tackler_1 AS tackler_1_player_name,
    h.tackler_2_id AS tackler_2_player_id, h.tackler_2 AS tackler_2_player_name,
    h.forced_fumble_player_id AS forced_fumble_player_id, h.forced_fumble_player AS forced_fumble_player_name,
    h.fumble_recovery_player_id AS fumble_recovery_player_id, h.fumble_recovery_player AS fumble_recovery_player_name,
    h.penalized_player_id AS penalty_player_id, h.penalized_player AS penalty_player_name,
    NULL, h.posteam_score - h.defteam_score, NULL, h.play_type = 'no_play' OR h.description LIKE '%Penalty on%',
    NULL, NULL,
    h.wp, h.wpa, h.vegas_wp, h.vegas_wpa,
    NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL,
    h.game_type, h.yardline, h.location_raw, h.exp_pts_after, h.boxscore_url
FROM fact_historical_plays h
LEFT JOIN dim_games g ON g.game_id = h.game_id;
"""
