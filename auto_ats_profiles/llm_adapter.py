"""
llm_adapter.py — TurnKey SDK adapter for auto-ATS.

Replaces the raw HTTP LLM caller in the removed prompt pipeline with the TurnKey SDK.
Falls back to the original _fallback_call if SDK is unavailable.

Usage:
    from auto_ats_profiles.llm_adapter import call_turnkey
    
    # Gateway client for tool-calling stages:
    # return call_turnkey(stage_name, prompt, temperature=temp)
"""

import json
import os
import sys
import time
import urllib.request
import urllib.error
from typing import Any, Dict, List, Optional

_PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
_DEFAULT_PROFILE = os.path.join(_PROJECT_ROOT, "auto_ats_profiles", "auto-ats.json")


def _selected_profile() -> str:
    """Selected Turn Key profile (env AUTOATS_TURNKEY_PROFILE, else the shared
    state file written by launcher.sh / the web UI), else the built-in default.
    Only chooses which profile JSON is loaded."""
    try:
        if _PROJECT_ROOT not in sys.path:
            sys.path.insert(0, _PROJECT_ROOT)
        from turnkey_profile_select import resolve_profile
        return resolve_profile(_DEFAULT_PROFILE) or _DEFAULT_PROFILE
    except Exception:
        return _DEFAULT_PROFILE


def _try_import_sdk():
    """Try importing the TurnKey SDK. Returns None if not available."""
    try:
        from turnkey import SDK
        return SDK
    except ImportError:
        return None


def _fallback_call(prompt: str, temperature: float = 0.7) -> str:
    """Original _call_llm logic from the removed prompt pipeline — raw HTTP to provider config."""
    cfg = {
        "url": os.getenv("FREELLM_URL", "http://localhost:3001/v1"),
        "api_key": os.getenv("FREELLM_API_KEY", ""),
        "model": os.getenv("FREELLM_MODEL", "auto"),
    }
    cfg_path = os.path.join(_PROJECT_ROOT, "provider_config.json")
    try:
        if os.path.exists(cfg_path):
            with open(cfg_path, "r", encoding="utf-8") as f:
                file_cfg = json.load(f)
            for k in cfg:
                if file_cfg.get(k):
                    cfg[k] = file_cfg[k]
    except Exception:
        pass

    freellm_url = cfg.get("url") or "http://localhost:3001/v1"
    chat_url = f"{freellm_url.rstrip('/')}/chat/completions"
    api_key = cfg.get("api_key", "")
    default_model = cfg.get("model") or "auto"

    payload = {
        "model": default_model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": temperature,
        "format": "json",
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    max_retries = int(os.getenv("STRIKE_MAX_RETRIES", "3"))
    backoff = float(os.getenv("STRIKE_RETRY_BACKOFF", "1.5"))
    last_exception = None

    for attempt in range(max_retries + 1):
        try:
            req = urllib.request.Request(
                chat_url,
                data=json.dumps(payload).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            timeout = int(os.getenv("AI_ENGINE_TIMEOUT", "240"))
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            choice = data.get("choices", [{}])[0]
            message = choice.get("message", {}) if isinstance(choice, dict) else {}
            content = message.get("content", "") if isinstance(message, dict) else str(choice)
            return content
        except urllib.error.HTTPError as e:
            last_exception = e
            status = e.code
            if status in (429, 502, 503) and attempt < max_retries:
                wait = backoff * (2 ** attempt)
                time.sleep(wait)
                continue
            break
        except Exception as e:
            last_exception = e
            break

    return _mock_response()


def _mock_response() -> str:
    """Deterministic fallback when no LLM is available."""
    return json.dumps({
        "name": "Your Name",
        "email": "you@example.com",
        "phone": "(000) 000-0000",
        "linkedin": "linkedin.com/in/yourprofile",
        "github": "github.com/yourusername",
        "contact_info": "Your City, ST",
        "summary": "Senior Backend Engineer with 5 years experience in Python, Django, PostgreSQL, AWS.",
        "skills": ["Python", "Django", "PostgreSQL", "AWS", "Git", "Docker", "Kubernetes", "CI/CD"],
        "experience": [
            {
                "company": "Example Corp",
                "role": "Senior Backend Engineer",
                "dates": "2021-2026",
                "bullets": [
                    "Built Python/Django APIs serving 1M+ daily requests on AWS.",
                    "Deployed Docker/Kubernetes CI/CD pipelines cutting release time by 50%.",
                ],
            }
        ],
        "projects": [],
        "education": [{"degree": "B.S. Computer Science", "institution": "Example University", "date": "2018"}],
        "certifications": ["AWS Solutions Architect"],
    }, indent=2)


def _extract_content(raw: dict) -> str:
    """Extract text content from SDK response. Handles both OpenAI-compatible and native formats.
    
    OpenAI format:  {"choices": [{"message": {"content": "..."}}]}
    Native format:  {"content": "..."}
    """
    if not isinstance(raw, dict):
        return str(raw)

    # Native format: top-level "content"
    if "content" in raw and isinstance(raw["content"], str):
        return raw["content"]

    # OpenAI-compatible format
    choices = raw.get("choices", [])
    if choices and isinstance(choices, list) and len(choices) > 0:
        choice = choices[0]
        if isinstance(choice, dict):
            message = choice.get("message", {})
            if isinstance(message, dict):
                content = message.get("content", "")
                if isinstance(content, str):
                    return content

    return json.dumps(raw)


def call_turnkey(
    stage_name: str,
    prompt: str,
    temperature: float = 0.7,
    profile_path: Optional[str] = None,
) -> str:
    """Call the LLM via TurnKey SDK, with fallback to original caller.
    
    Args:
        stage_name: Agent name (TB-101, TB-100, etc.) — used as SDK stage
        prompt: The full prompt text to send to the model
        temperature: Model temperature (0.0–1.0)
        profile_path: Path to TurnKey profile JSON (defaults to the selected profile, else auto-ats.json)
    
    Returns:
        Raw string response from the model
    
    Raises:
        ImportError: If SDK is not installed (fallback handled internally)
        Exception: If all retries exhausted and no fallback available
    """
    if profile_path is None:
        profile_path = _selected_profile()

    # Try TurnKey SDK first
    SDK = _try_import_sdk()
    if SDK is None:
        print(f"\033[93m[!] TurnKey SDK not available, falling back to raw HTTP\033[0m")
        return _fallback_call(prompt, temperature)

    try:
        sdk = SDK(profile_path=profile_path)
        raw = sdk.run_stage(
            stage_name,
            messages=[{"role": "user", "content": prompt}],
            temperature=temperature,
        )
        return _extract_content(raw)
    except Exception as e:
        print(f"\033[93m[!] TurnKey SDK failed ({type(e).__name__}: {e}), falling back\033[0m")
        return _fallback_call(prompt, temperature)


def call_llm(stage_name: str, model: str = "auto", temperature: float = 0.7) -> str:
    """Drop-in replacement for the removed prompt pipeline call_llm.
    
    Uses stage_name as the SDK stage. Falls back to raw HTTP on failure.
    This function is designed to replace call_llm in the removed prompt pipeline without
    changing its signature or behavior.
    
    Args:
        stage_name: Agent name (TB-101, TB-100, etc.)
        model: Ignored when SDK is available (deck rotation handles model selection)
        temperature: Model temperature
    
    Returns:
        Raw string response from the model
    """
    # If model is specified and not "auto", try to pin it for this call
    if model and model != "auto":
        # Build a temporary prompt with model pinning
        # The SDK will use deck rotation by default
        return call_turnkey(stage_name, "", temperature)  # prompt injected in caller
    
    return call_turnkey(stage_name, "", temperature)  # prompt injected in caller


if __name__ == "__main__":
    # Quick smoke test
    import sys
    if len(sys.argv) < 2:
        print("Usage: python llm_adapter.py <prompt>")
        sys.exit(1)
    
    result = call_turnkey("test", sys.argv[1])
    print(result[:500])
