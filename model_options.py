"""Supply decision model choices for AstrBot dashboards before native support."""

from astrbot.core.provider.register import provider_cls_map


def add_decision_model_options(context, config, fields):
    schema = getattr(config, "schema", None)
    if not schema:
        return

    manager = context.provider_manager
    choices = {}
    for entry in manager.providers_config:
        if not entry.get("enable"):
            continue
        provider = manager.get_merged_provider_config(entry)
        kind = provider.get("provider_type")
        if not kind and (metadata := provider_cls_map.get(provider.get("type"))):
            kind = metadata.provider_type.value
        if kind == "decision" and (provider_id := provider.get("id")):
            model = provider.get("model") or provider_id
            source = provider.get("provider_source_id") or provider.get("type")
            details = " / ".join(part for part in (source, provider_id) if part and part != model)
            choices[provider_id] = f"{model}（{details}）" if details else model

    for field in fields:
        if field not in schema:
            continue
        options = {"": "留空 · 使用默认行为", **choices}
        if (saved := config.get(field)) and saved not in options:
            options[saved] = f"{saved}（当前不可用）"
        schema[field].update(options=list(options), labels=list(options.values()))
