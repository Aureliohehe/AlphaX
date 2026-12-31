"""Coordinate confirmation windows across single-factor and pool experiments."""


def _find_confirmation(db, scope, start, end, pending):
    return db.execute("""
        SELECT id FROM candidate_validations WHERE window_start <= ? AND window_end >= ?
          AND (NOT ? OR report_sha256 IS NULL)
          AND ((market=? AND universe=?) OR json_extract(protocol_json, '$.scope.inputs.panel.sha256')=?)
        UNION ALL
        SELECT id FROM factor_pool_runs WHERE window_start <= ? AND window_end >= ?
          AND (NOT ? OR report_sha256 IS NULL)
          AND ((market=? AND universe=?) OR panel_sha256=?)
        LIMIT 1
    """, (end, start, pending, scope["market"], scope["universe"], scope["panel_sha256"]) * 2).fetchone()


def reserved_confirmation(db, scope, start, end):
    return _find_confirmation(db, scope, start, end, False) or db.execute("""
        SELECT id FROM bench_windows WHERE window_start <= ? AND window_end >= ?
        AND ((market=? AND universe=?) OR panel_sha256=?) LIMIT 1
    """, (end, start, scope["market"], scope["universe"], scope["panel_sha256"])).fetchone()


def pending_confirmation(db, scope, start, end):
    return _find_confirmation(db, scope, start, end, True)


def assert_unexposed(db, scope, start, end):
    exposure = db.execute("""
        SELECT e.id FROM evaluations e JOIN sessions s ON s.id=e.session_id
        WHERE e.attempts > 0 AND json_extract(s.scope,'$.windows.train[1]') >= ?
          AND json_extract(s.scope,'$.windows.train[0]') <= ?
          AND ((json_extract(s.scope,'$.market')=? AND json_extract(s.scope,'$.universe')=?)
               OR json_extract(s.scope,'$.inputs.panel.sha256')=?)
        UNION ALL
        SELECT id FROM factor_pool_runs WHERE started_at IS NOT NULL
          AND json_extract(manifest_json,'$.scope.windows.train[1]') >= ?
          AND json_extract(manifest_json,'$.scope.windows.train[0]') <= ?
          AND ((market=? AND universe=?) OR panel_sha256=?)
        UNION ALL
        SELECT id FROM factor_search_runs WHERE started_at IS NOT NULL
          AND window_end >= ? AND window_start <= ?
          AND ((market=? AND universe=?) OR panel_sha256=?)
        LIMIT 1
    """, (start, end, scope["market"], scope["universe"], scope["panel_sha256"]) * 3).fetchone()
    if exposure is not None:
        raise ValueError("Confirmation window overlaps an executed development diagnostic")
