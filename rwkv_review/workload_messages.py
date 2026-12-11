"""The fork's messages of its workload simulations (proto/anki/scheduler.proto:
`SimulateFsrsReviewRequest` with the fork's fields, `RwkvComparisonOptions`,
`SimulateFsrsWorkloadResponse` with the fork's fields,
`SimulateFsrsPresetWorkload`, `RwkvComparisonResponse`), made at run time
from the fork's field numbers, so that their bytes are the fork's. Stock
Anki has a `SimulateFsrsReviewRequest` and a `SimulateFsrsWorkloadResponse`
of its own, without the fork's fields: these are kept apart from them, in a
package of their own (`rwkv_fukibi.scheduler`). Enums are their numbers."""

from __future__ import annotations

from typing import Any

PACKAGE = "rwkv_fukibi.scheduler"
_messages: dict[str, Any] = {}


def messages() -> dict[str, Any]:
    if _messages:
        return _messages
    from google.protobuf import descriptor_pb2, descriptor_pool, message_factory

    F = descriptor_pb2.FieldDescriptorProto
    pool = descriptor_pool.Default()
    file = descriptor_pb2.FileDescriptorProto(name="rwkv_fukibi/workload_fork.proto", package=PACKAGE, syntax="proto3")

    def add(name: str, fields: list[tuple]) -> Any:
        message = file.message_type.add(name=name)
        for number, field_name, kind, *more in fields:
            options = more[0] if more else {}
            if "map" in options:
                key_kind, value_kind = options["map"]
                entry_name = "".join(part.capitalize() for part in field_name.split("_")) + "Entry"
                entry = message.nested_type.add(name=entry_name)
                entry.options.map_entry = True
                entry.field.add(name="key", number=1, type=key_kind, label=F.LABEL_OPTIONAL)
                entry.field.add(name="value", number=2, type=value_kind, label=F.LABEL_OPTIONAL)
                message.field.add(name=field_name, number=number, type=F.TYPE_MESSAGE, label=F.LABEL_REPEATED, type_name=f".{PACKAGE}.{name}.{entry_name}")
                continue
            item = message.field.add(name=field_name, number=number, type=kind, label=F.LABEL_REPEATED if options.get("repeated") else F.LABEL_OPTIONAL)
            if "type_name" in options:
                item.type_name = options["type_name"]
            if options.get("optional"):
                item.proto3_optional = True
                item.oneof_index = len(message.oneof_decl)
                message.oneof_decl.add(name="_" + field_name)
        return message

    U32, I32, FL, BO, ST, MSG = F.TYPE_UINT32, F.TYPE_INT32, F.TYPE_FLOAT, F.TYPE_BOOL, F.TYPE_STRING, F.TYPE_MESSAGE
    rep = {"repeated": True}
    add("RwkvComparisonOptions", [(1, "learner", I32), (2, "scenario", I32), (3, "repetitions", U32), (4, "compare_both_learners", BO)])
    add(
        "SimulateFsrsReviewRequest",
        [
            (1, "params", FL, rep),
            (2, "desired_retention", FL),
            (3, "deck_size", U32),
            (4, "days_to_simulate", U32),
            (5, "new_limit", U32),
            (6, "review_limit", U32),
            (7, "max_interval", U32),
            (8, "search", ST),
            (9, "new_cards_ignore_review_limit", BO),
            (10, "easy_days_percentages", FL, rep),
            (11, "review_order", I32),
            (12, "suspend_after_lapse_count", U32, {"optional": True}),
            (13, "historical_retention", FL),
            (14, "learning_step_count", U32),
            (15, "relearning_step_count", U32),
            (16, "review_fuzz_base", FL, {"optional": True}),
            (17, "review_fuzz_factor_short", FL, {"optional": True}),
            (18, "review_fuzz_factor_mid", FL, {"optional": True}),
            (19, "review_fuzz_factor_long", FL, {"optional": True}),
            (21, "help_me_decide_transition_blend_alpha", FL, {"optional": True}),
            (22, "help_me_decide_enforce_monotonic_success_grade_probs", BO, {"optional": True}),
            (23, "simulate_dynamic_desired_retention", BO),
            (24, "fsrs_dynamic_desired_retention_params", FL, rep),
            (25, "fsrs_dynamic_desired_retention_weights", FL, rep),
            (26, "fsrs_dynamic_desired_retention_avg_drs", FL, rep),
            (27, "fsrs_dynamic_desired_retention_min", FL),
            (28, "fsrs_dynamic_desired_retention_max", FL),
            (29, "fsrs_dynamic_desired_retention_fsrs_eq_weights", FL, rep),
            (30, "fsrs_dynamic_desired_retention_fsrs_eq_drs", FL, rep),
            (31, "fsrs_dynamic_desired_retention_clamp", BO),
            (32, "fsrs_dynamic_desired_retention_fixed_target_weights", FL, rep),
            (33, "fsrs_dynamic_desired_retention_fixed_target_drs", FL, rep),
            (34, "split_workload_by_preset", BO),
            (35, "workload_preset_label", ST),
            (36, "rwkv_workload_sample_limit", U32),
            (37, "rwkv_workload_target_step", U32),
            (38, "rwkv_workload_state_update_interval", U32),
            (39, "rwkv_comparison", MSG, {"type_name": f".{PACKAGE}.RwkvComparisonOptions", "optional": True}),
        ],
    )
    add(
        "SimulateFsrsPresetWorkload",
        [
            (1, "name", ST),
            (2, "cost", 0, {"map": (U32, FL)}),
            (3, "review_count", 0, {"map": (U32, U32)}),
            (4, "learn_count", 0, {"map": (U32, U32)}),
            (5, "memorized", 0, {"map": (U32, FL)}),
            (6, "weighted_memorized", 0, {"map": (U32, FL)}),
            (7, "reviewless_end_memorized", 0, {"map": (U32, FL)}),
            (8, "reviewless_end_weighted_memorized", 0, {"map": (U32, FL)}),
        ],
    )
    add(
        "SimulateFsrsWorkloadResponse",
        [
            (1, "cost", 0, {"map": (U32, FL)}),
            (2, "reviewless_end_memorized", FL),
            (3, "memorized", 0, {"map": (U32, FL)}),
            (4, "review_count", 0, {"map": (U32, U32)}),
            (5, "review_time_r_bucket_count", U32),
            (6, "review_time_s_bucket_count", U32),
            (7, "review_time_again_seconds", FL, rep),
            (8, "review_time_hard_seconds", FL, rep),
            (9, "review_time_sample_counts", U32, rep),
            (10, "review_time_again_coeffs", FL, rep),
            (11, "review_time_hard_coeffs", FL, rep),
            (12, "review_time_good_seconds", FL, rep),
            (13, "review_time_easy_seconds", FL, rep),
            (14, "review_time_good_coeffs", FL, rep),
            (15, "review_time_easy_coeffs", FL, rep),
            (16, "review_time_grade_weights", FL, rep),
            (17, "review_time_transition_probs", FL, rep),
            (18, "review_time_transition_counts", U32, rep),
            (19, "review_time_success_grade_probs", FL, rep),
            (20, "review_time_success_grade_counts", U32, rep),
            (21, "weighted_memorized", 0, {"map": (U32, FL)}),
            (22, "reviewless_end_weighted_memorized", FL),
            (23, "preset_workload", MSG, {"repeated": True, "type_name": f".{PACKAGE}.SimulateFsrsPresetWorkload"}),
        ],
    )
    response = f".{PACKAGE}.SimulateFsrsWorkloadResponse"
    add(
        "RwkvComparisonResponse",
        [
            (1, "fsrs", MSG, {"type_name": response}),
            (2, "rwkv", MSG, {"type_name": response}),
            (3, "total_cards", U32),
            (4, "sampled_cards", U32),
            (5, "estimated_fsrs_states", U32),
            (6, "fsrs_scored_by_fsrs", MSG, {"type_name": response}),
            (7, "rwkv_scored_by_fsrs", MSG, {"type_name": response}),
            (8, "fsrs_scored_by_rwkv", MSG, {"type_name": response}),
            (9, "rwkv_scored_by_rwkv", MSG, {"type_name": response}),
            (10, "background_reviews", U32),
            (11, "other_learner", MSG, {"type_name": f".{PACKAGE}.RwkvComparisonResponse"}),
        ],
    )
    try:
        pool.Add(file)
    except TypeError:
        pass  # added before (the add-on loaded again)
    for message in file.message_type:
        _messages[message.name] = message_factory.GetMessageClass(pool.FindMessageTypeByName(f"{PACKAGE}.{message.name}"))
    return _messages


def workload_response(values: dict[str, Any]) -> Any:
    """A `SimulateFsrsWorkloadResponse` of the fork from workload.py's dict."""
    message = messages()["SimulateFsrsWorkloadResponse"]()
    for name in ("cost", "memorized", "weighted_memorized", "review_count"):
        for key, value in (values.get(name) or {}).items():
            getattr(message, name)[int(key)] = value
    for name in ("reviewless_end_memorized", "reviewless_end_weighted_memorized", "review_time_r_bucket_count", "review_time_s_bucket_count"):
        if name in values:
            setattr(message, name, values[name])
    for name, value in values.items():
        if name.startswith("review_time_") and isinstance(value, list):
            getattr(message, name).extend(value)
    return message


def comparison_response(values: dict[str, Any]) -> Any:
    message = messages()["RwkvComparisonResponse"]()
    for name in ("total_cards", "sampled_cards", "estimated_fsrs_states", "background_reviews"):
        setattr(message, name, int(values.get(name, 0)))
    for name in ("fsrs", "rwkv", "fsrs_scored_by_fsrs", "rwkv_scored_by_fsrs", "fsrs_scored_by_rwkv", "rwkv_scored_by_rwkv"):
        if name in values:
            getattr(message, name).CopyFrom(workload_response(values[name]))
    if "other_learner" in values:
        message.other_learner.CopyFrom(comparison_response(values["other_learner"]))
    return message
