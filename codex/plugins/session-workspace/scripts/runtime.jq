# One pane-runtime resolver for validation and plan/adapter launch identity.
def pane_runtime(cfg; pane):
  if pane | has("runtime") then pane.runtime else cfg.roles[pane.role].runtime end;

# Project layouts only. The adapter keeps the historical "1" for an omitted
# mode. Reports call that mode "both". Object addition preserves explicit false.
def compact_knowledge($default_mode):
  {auto_recall: $default_mode, recall_on_agent_messages: true} + (.peers.knowledge // {});

def knowledge_summary:
  "auto_recall=\(.auto_recall) recall_on_agent_messages=\(.recall_on_agent_messages)";

def compact_notifications:
  {routine: true, acknowledgement: true, milestone: true, decision: true,
   blocker: true, handover: true, completion: true} + (.peers.notifications // {});

def notification_summary:
  "optional Chat updates " + (to_entries | map("\(.key)=\(.value)") | join(" "));

# A compact worker stores a complete choice, including provider defaults.
# The stored agent object replaces both role fields even after a config edit.
def compact_choice(role; pane):
  (pane.agent // role.agent // {}) as $a
  | {runtime: (pane.runtime // role.runtime), model: ($a.model // "inherit"), effort: ($a.effort // "inherit")};

# The effort that a role gets when its choice moves to another provider: its own
# default if every provider has that level, else the first one in its list.
def switched_effort($cfg; $role):
  [($cfg.peers.defaults[$role].effort | select(IN("low", "medium", "high", "xhigh", "max"))),
   $cfg.peers.efforts[$role][0], "inherit"] | map(select(. != null))[0];

# The default choice of a role in a project layout. With `models`, a reviewer
# gets the listed provider that its owner does not use, unless the file names
# the reviewer's model.
def role_choice($cfg; $role; $owner_runtime):
  compact_choice($cfg.roles[$role]; {})
  | $cfg.peers.models as $models
  | if $models == null or $role != "reviewer" or $cfg.peers.defaults.reviewer.model != null then .
    else (if $owner_runtime == "codex" then "claude" else "codex" end) as $other
      | .runtime = (if $models | has($other) then $other else $cfg.roles.executor.runtime end)
      | .model = $models[.runtime][0]
    end;

# Accept provider identifiers, never a program, command line, or config fragment.
# The provider decides which model names and effort levels it actually supports.
def valid_choice:
  def token(pattern): type == "string" and . != "null" and test(pattern);
  try (type == "object" and (.runtime == "codex" or .runtime == "claude")
       and (.model | token("\\A[A-Za-z0-9][A-Za-z0-9._:/+@\\[\\]-]*\\z"))
       and (.effort | token("\\A[A-Za-z0-9][A-Za-z0-9_-]*\\z"))) catch false;

# --runtime, --model and --effort ("" when not given) on top of $base. With
# `models`, a model selects its provider. Another provider than $base has takes
# that provider's defaults.
def apply_flags($cfg; $role; $base; $flags):
  $cfg.peers.models as $models
  | (if $flags.runtime != "" then $flags.runtime
     else ([($models // {}) | to_entries[] | select(.value | index($flags.model)) | .key][0] // $base.runtime) end) as $provider
  | (if $provider == $base.runtime then $base
     else {model: (($models // {})[$provider][0] // "inherit"), effort: switched_effort($cfg; $role)} end) as $rest
  | {runtime: $provider,
     model: (if $flags.model == "" then $rest.model else $flags.model end),
     effort: (if $flags.effort == "" then $rest.effort else $flags.effort end)};

# What a running orchestrator uses. $launched is the provider in its launch marker,
# or "". Without a record, its settings come from the project file, which may name
# another provider by now: then take the defaults of the one that runs.
def running_choice($cfg; $role; $base; $launched):
  if $launched == "codex" or $launched == "claude"
  then apply_flags($cfg; $role; $base; {runtime: $launched, model: "", effort: ""}) else $base end;

# Why a choice may not start, or null. $only names the fields to compare with the lists.
def choice_error($cfg; $role; $only):
  . as $c
  | $cfg.peers.models as $models
  | $cfg.peers.efforts[$role] as $efforts
  | def checked($field): $only | index($field) != null;
    def allowed: [$models | to_entries[] | .key + ": " + (.value | join(", "))] | join("; ");
    if (valid_choice | not) then "expected --runtime codex or claude and plain model and effort identifiers"
    elif $models != null and checked("runtime") and ($models | has($c.runtime) | not) then
      "runtime \($c.runtime) is not in models. Allowed: " + ($models | keys_unsorted | join(", "))
    elif $models != null and checked("model") and ($models[$c.runtime] // [] | index($c.model)) == null then
      "model \($c.model) is not listed for \($c.runtime) in models. Allowed: " + allowed
    elif $efforts != null and checked("effort") and ($efforts | index($c.effort)) == null then
      "effort \($c.effort) is not in efforts.\($role). Allowed: " + ($efforts | join(", "))
    else null end;

# The choice of one start: {choice} or {error}. $live is true when $base already
# runs under $name. That one keeps its settings, so only the given flags are
# compared with the lists, and another setting is refused.
def start_choice($cfg; $role; $base; $flags; $live; $name):
  apply_flags($cfg; $role; $base; $flags) as $choice
  | (if $live then [$flags | to_entries[] | select(.value != "") | .key] else ["runtime", "model", "effort"] end) as $only
  | ($choice | choice_error($cfg; $role; $only)) as $error
  | if $error != null then {error: $error}
    elif $live and $choice != $base then {error: ($name + " already has different launch settings. Check status or use a new "
      + (if $role == "orchestrator" then "number." else "label." end))}
    else {choice: $choice} end;
