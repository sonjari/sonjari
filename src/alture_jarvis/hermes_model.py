"""Read the selected local runner and splice only its YAML scalars."""

import json
import os
from urllib.parse import urlsplit

import yaml

from .mcp_connect import _hermes_mapping, _yaml_child


def _endpoint(url):
    if not isinstance(url, str):
        return None
    try:
        parsed = urlsplit(url)
        if parsed.scheme in ("http", "https") and parsed.hostname in ("127.0.0.1", "localhost", "::1", "0.0.0.0", "::"):
            return parsed.port or (443 if parsed.scheme == "https" else 80)
    except (TypeError, ValueError):
        pass
    return None


def _scalar_edits(text, changes):
    root = yaml.compose(text)
    spans = []
    for path, old, new, is_key in changes:
        node = root
        for key in path[:-1]:
            node = node.value[key] if isinstance(key, int) else _yaml_child(node, key)
        key = path[-1]
        if is_key:
            node = next(k for k, _ in node.value if k.value == key)
        else:
            node = node.value[key] if isinstance(key, int) else _yaml_child(node, key)
        if (not isinstance(node, yaml.ScalarNode) or node.style in ("|", ">")
                or node.start_mark.line != node.end_mark.line or node.value != str(old)):
            raise ValueError("model_edit_unsupported")
        spans.append((node.start_mark.index, node.end_mark.index, json.dumps(new, ensure_ascii=False)))
    if any(isinstance(t, (yaml.AnchorToken, yaml.AliasToken)) for t in yaml.scan(text)):
        raise ValueError("model_edit_unsupported")
    for start, end, replacement in sorted(spans, reverse=True):
        text = text[:start] + replacement + text[end:]
    _hermes_mapping(text)
    return text


def model_choice(text, config, *, apply=False):
    data = _hermes_mapping(text)
    model = data.get("model")
    if not isinstance(model, dict) or not isinstance(model.get("default"), str):
        return None, text
    name = model["default"]
    provider = model.get("provider")
    providers = data.get("providers")
    if not isinstance(provider, str):
        return None, text
    provider_id = provider.removeprefix("custom:")
    spec = providers.get(provider_id, {}) if isinstance(providers, dict) else {}
    if not isinstance(spec, dict):
        return None, text
    named = provider in ("ollama", "ollama-local", "custom:ollama-local")
    local_port = _endpoint(config.ollama_base_url)
    urls = [v for v in (model.get("base_url"), spec.get("api"), spec.get("base_url")) if v]
    if named and not urls:
        endpoint = os.environ.get("OLLAMA_HOST") or "http://localhost:11434"
        urls.append(endpoint if "://" in endpoint else "http://" + endpoint)
    if (not local_port or not named and not urls
            or any(_endpoint(url) != local_port for url in urls)
            or not named and provider != "custom" and not spec):
        return None, text
    wanted = config.ollama_model
    if not wanted:
        return None, text
    window = config.num_ctx_for("chat")
    changes = []
    contexts = []
    def field(mapping, prefix, key, desired):
        if key in mapping and mapping[key] != desired:
            changes.append(((*prefix, key), mapping[key], desired, False))

    def context_fields(mapping, prefix):
        for key in ("ollama_num_ctx", "context_length"):
            if key in mapping and mapping[key] is not None:
                contexts.append(mapping[key])
                field(mapping, prefix, key, window)

    field(model, ("model",), "default", wanted)
    context_fields(model, ("model",))
    prefix = ("providers", provider_id)
    if spec.get("model") == name:
        field(spec, prefix, "model", wanted)
    context_fields(spec, prefix)
    models = spec.get("models", {})
    if isinstance(models, dict):
        selected = wanted if wanted in models else name
        if selected in models:
            if selected != wanted:
                changes.append(((*prefix, "models", selected), selected, wanted, True))
            if isinstance(models[selected], dict):
                context_fields(models[selected], (*prefix, "models", selected))
    elif isinstance(models, list):
        for i, item in enumerate(models):
            if item == name and name != wanted:
                changes.append(((*prefix, "models", i), name, wanted, False))
            elif isinstance(item, dict) and item.get("id") == name:
                field(item, (*prefix, "models", i), "id", wanted)
                context_fields(item, (*prefix, "models", i))
    if name == wanted and all(ctx == window for ctx in contexts):
        return None, text
    # Without a configured window, set an explicit model-level window on consent.
    overlap = {"hermes": {"name": name, "context_length": next(iter(contexts), None)},
               "sonjari": {"name": wanted, "context_length": window},
               "max_loaded_models": os.environ.get("OLLAMA_MAX_LOADED_MODELS"),
               "warning": "OLLAMA_MAX_LOADED_MODELS가 1이면 같은 PC에서 모델이 하나씩만 올라가 멈출 수 있습니다.",
               "choice": {"id": "match_model", "label": "손자리와 같은 모델로 맞추기", "default": False}}
    if apply:
        text = _scalar_edits(text, changes)
        if not contexts:
            from .mcp_connect import _yaml_insert
            node = _yaml_child(yaml.compose(text), "model")
            if "context_length" in model:
                raise ValueError("model_edit_unsupported")
            text = _yaml_insert(text, node, "context_length", window, "\r\n" if "\r\n" in text else "\n")
        if model_choice(text, config)[0]:
            raise ValueError("model_edit_unsupported")
    return overlap, text
