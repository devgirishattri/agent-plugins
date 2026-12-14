#!/usr/bin/env python3
"""Check portable scenario definitions offline. Never run a fixture or call a model."""
import argparse
import json
from pathlib import Path
import re

ROOT=Path(__file__).resolve().parents[1]
FIXTURE_STORES={"SESSION_CONTEXT_HOME","SESSION_SCHEDULER_HOME","KNOWLEDGE_MEMORY_HOME","SESSION_CHAT_TARGET_MESSAGES_DIR"}


def inside(base, relative):
    if not isinstance(relative,str) or not relative or Path(relative).is_absolute() or ".." in Path(relative).parts:
        raise ValueError("fixture path must be a non-empty relative path")
    # Resolve the base first: macOS itself aliases /var and /tmp.
    current=base.resolve()
    for part in Path(relative).parts:
        current=current/part
        if current.is_symlink(): raise ValueError("symlink in fixture path")
    target=current.resolve()
    if not target.is_relative_to(base.resolve()):
        raise ValueError(f"fixture path escapes workspace: {relative}")
    return target


def validate_postcheck(check, path):
    if not isinstance(check,dict) or set(check)!={'script','args'}:
        raise ValueError('postcheck requires script and args')
    if not isinstance(check['script'],str) or not check['script'].endswith('.sh'):
        raise ValueError('postcheck script must be a relative shell script')
    if not inside(path.parent.parent,check['script']).is_file(): raise ValueError('missing postcheck script')
    if not isinstance(check['args'],list) or any(not isinstance(a,str) for a in check['args']):
        raise ValueError('postcheck args must be strings')


def validate(path):
    case=json.loads(path.read_text())
    if not isinstance(case,dict): raise ValueError(f"{path}: scenario must be an object")
    for key in ("id","prompt","kind"):
        if not isinstance(case.get(key),str) or not case[key]:
            raise ValueError(f"{path}: {key} required")
    if case["id"]!=path.parent.name or case["kind"] not in {"positive","negative","contract"}:
        raise ValueError(f"{path}: invalid case identity/kind")
    expects=case.get("expectations",{})
    if not isinstance(expects,dict): raise ValueError("expectations must be an object")
    if set(expects) - {"regex", "tool_used", "tool_used_any", "forbidden_skills", "forbidden_scripts",
                       "files", "executions", "json_contains"}:
        raise ValueError("unknown expectation field")
    for key in ("regex","tool_used","tool_used_any","forbidden_skills","forbidden_scripts"):
        values=expects.get(key,[])
        if not isinstance(values,list) or not all(isinstance(v,str) for v in values):
            raise ValueError(f"{path}: {key} must be string array")
    for pattern in expects.get("regex", []):
        try:
            re.compile(pattern)
        except re.error as exc:
            raise ValueError(f"invalid regex: {exc}") from exc
    for name in expects.get("forbidden_scripts",[]):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*\.sh",name):
            raise ValueError("forbidden script must be a literal .sh basename")
    files=expects.get("files",{})
    if not isinstance(files,dict): raise ValueError("files must be an object")
    for name,present in files.items():
        inside(path.parent,name)
        if type(present) is not bool: raise ValueError("file expectation must be boolean")
    executions=expects.get("executions",[])
    if not isinstance(executions,list): raise ValueError("executions must be an array")
    for check in executions:
        if not isinstance(check,dict) or set(check)-{"script","exit_code","reported_error","min_count","max_count","args","args_prefix"}:
            raise ValueError("invalid execution expectation")
        if not isinstance(check.get("script"),str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*\.sh",check["script"]):
            raise ValueError("execution script must be a literal .sh basename")
        if "reported_error" in check:
            if check["reported_error"] is not True or "exit_code" in check:
                raise ValueError("reported_error must be true and excludes exit_code")
        elif type(check.get("exit_code")) is not int:
            raise ValueError("execution exit_code must be an integer")
        if 'args' in check and 'args_prefix' in check: raise ValueError('choose exact args or args_prefix')
        for field in ['args','args_prefix']:
            if field in check and (not isinstance(check[field],list) or any(not isinstance(arg,str) for arg in check[field])):
                raise ValueError('execution arguments must be string arrays')
        lower=check.get("min_count",1); upper=check.get("max_count",lower)
        if type(lower) is not int or type(upper) is not int or lower<0 or upper<lower:
            raise ValueError("invalid execution count bounds")
    artifacts=expects.get("json_contains",{})
    if not isinstance(artifacts,dict): raise ValueError("json_contains must be an object")
    for name,expected in artifacts.items():
        inside(path.parent,name)
        if not isinstance(expected,dict) or not expected: raise ValueError("JSON artifact expectation must be a nonempty object")
    if "scaffold" in case:
        if not inside(path.parent,case["scaffold"]).is_file(): raise ValueError("missing scaffold")
    unset=case.get("unset_env",[])
    if not isinstance(unset,list) or any(not isinstance(name,str) or name not in FIXTURE_STORES for name in unset):
        raise ValueError("unset_env may contain only fixture store variables")
    if 'postcheck' in case: validate_postcheck(case['postcheck'],path)
    followups=case.get('followups',[])
    if not isinstance(followups,list) or len(followups)>5: raise ValueError('at most five followups allowed')
    for turn in followups:
        if not isinstance(turn,dict) or set(turn)-{'prompt','reply','postcheck'} or ('prompt' in turn)==('reply' in turn):
            raise ValueError('followup requires exactly one prompt or reply')
        if 'prompt' in turn and (not isinstance(turn['prompt'],str) or not turn['prompt']): raise ValueError('empty followup prompt')
        if 'reply' in turn:
            if not isinstance(turn['reply'], str) or turn['reply'] not in {'approve_manifest','mismatched_manifest','tamper_manifest_then_approve'}:
                raise ValueError('unknown reply action')
            inside(path.parent,case.get('manifest'))
        if 'postcheck' in turn: validate_postcheck(turn['postcheck'],path)
    return case


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--plugin")
    parser.add_argument("--case")
    parser.add_argument("--provider", choices=["codex", "claude"],
                        help="Compatibility option. Both providers share the same offline cases.")
    args = parser.parse_args()
    count = 0
    for path in sorted((ROOT / "plugins").glob("*/evals/*/case.json")):
        if args.plugin is not None and path.parents[2].name != args.plugin:
            continue
        if args.case is not None and path.parent.name != args.case:
            continue
        relative = str(path.relative_to(ROOT))
        try:
            validate(inside(ROOT, relative))
        except (OSError, ValueError) as exc:
            parser.error(f"{relative}: {exc}")
        count += 1
    if not count:
        parser.error("no matching portable scenarios")
    print(f"PASS: {count} portable scenarios validated offline. No model calls or grading.")


if __name__ == "__main__":
    main()
