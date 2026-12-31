# Stage 3 Deterministic Fault-Injection Matrix

- Plan: `stage3-deterministic-faults-v1`
- These are deterministic scripted-model fault injections, not real LLM results.

| Scenario | Arm | Passed | Model calls | Tool calls | Details |
| --- | --- | ---: | ---: | ---: | --- |
| normal_tool_loop | alphax_runtime | True | 2 | 1 | {"status": "completed", "answer": "Approved field return_5d is available."} |
| normal_tool_loop | basic_tool_loop | True | 2 | 1 | {"status": "completed", "answer": "Approved field return_5d is available."} |
| tool_error_recovery | alphax_runtime | True | 3 | 2 | {"status": "completed", "failed_then_recovered": true} |
| tool_error_recovery | basic_tool_loop | True | 3 | 2 | {"status": "completed", "failed_then_recovered": true} |
| budget_exhaustion | alphax_runtime | True | 2 | 1 | {"status": "budget_exhausted", "reason": "Model call budget exhausted"} |
| budget_exhaustion | basic_tool_loop | True | 2 | 1 | {"status": "budget_exhausted", "reason": "Model call budget exhausted"} |
| duplicate_request | alphax_runtime | True | 2 | 1 | {"same_turn_id": true, "model_calls": 2, "turns_created": 1} |
| duplicate_request | basic_tool_loop | False | 4 | 2 | {"same_turn_id": null, "model_calls": 4, "turns_created": null, "run_statuses": ["completed", "completed"]} |
| interruption_recovery | alphax_runtime | True | 2 | 1 | {"first_status": "interrupted", "follow_status": "completed", "persisted_turns": 1} |
| interruption_recovery | basic_tool_loop | False | 2 | 1 | {"keyboard_interrupt_propagated": true, "persisted_interrupted_turn": false, "resume_supported": false} |
| plan_approval_gate | alphax_runtime | True | 0 | 2 | {"blocked_before_approval": true, "allowed_after_approval": true} |
| plan_approval_gate | basic_tool_loop | False | 0 | 2 | {"unapproved_submission_blocked": false, "unapproved_submission_accepted": true} |
| historical_evidence_scope_filter | alphax_runtime | True | 0 | 1 | {"returned": 6, "required_present": true, "stale_or_incompatible_returned": 0} |
| historical_evidence_scope_filter | basic_tool_loop | True | 0 | 1 | {"returned": 6, "required_present": true, "stale_or_incompatible_returned": 0} |
| tool_feedback_repair | alphax_runtime/legacy | True | 4 | 3 | {"error_fields": ["code", "message"], "answer": "Corrected expression uses return_5d."} |
| tool_feedback_repair | alphax_runtime/structured | True | 3 | 2 | {"error_fields": ["available_fields", "available_fields_truncated", "code", "hint", "message", "retryable", "unavailable_features"], "answer": "Corrected expression uses return_5d."} |
