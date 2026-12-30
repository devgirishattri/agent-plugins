include "runtime";

## validate-structural.jq — pure jq half of workspace.json validation.
##
## validate-config.sh runs this filter against the token-interpolated config
## and gets back a flat JSON array of human-readable error strings (empty
## array == passes every rule this file knows how to check). Anything that
## needs the filesystem (cwd/symlink escape, secrets file mode/ownership/
## git-ignore) is NOT here — see validate-config.sh's bash-side checks for
## that half.
##
## There is no bundled JSON Schema validator in this toolchain, so this file
## hand-rolls both the structural checks (unknown keys, required keys, basic
## types) that workspace.schema.json documents, and the cross-field business
## rules a JSON Schema cannot express at all.

def chk(o; allowed; required; lbl):
  if (o | type) == "object" then
    (
      (((o | keys) - allowed)[] | "unknown key in " + lbl + ": " + .),
      (required[] as $k | select((o | has($k)) | not) | "missing required key in " + lbl + ": " + $k)
    )
  else
    "expected an object at " + lbl + ", got " + (o | type)
  end;

# Reject values that turn into different paths in shell or TSV transport.
def valid_store_path:
  type == "string" and length > 0 and (explode | all(. >= 32));

# Guard every secret field's type before iterating or invoking string filters.
# Error messages contain policy names/keys only; values are never loaded here.
def secret_validation_errors:
  . as $cfg | (.secrets // {}) as $s |
  if ($s | type) != "object" then empty else
    (if ($s | has("allow")) and ($s.allow | type) != "array" then
       "secrets.allow must be an array"
     elif ($s.allow | type) == "array" then
       ($s.allow | to_entries[] | .key as $i | .value |
         (if type == "string" then .
          elif type == "object" then .key
          else null end) as $key |
         (if type == "object" then
            chk(.; ["key", "roles"]; ["key", "roles"]; "secrets.allow[" + ($i | tostring) + "]"),
            (if (.roles | type) != "array" then
               "secrets.allow[" + ($i | tostring) + "].roles must be an array"
             else
               (if (.roles | length) != (.roles | unique | length) then
                  "secrets.allow[" + ($i | tostring) + "].roles contains duplicate roles"
                else empty end),
               (.roles[] |
                if type != "string" then "secrets.allow roles must be role-name strings"
                else empty end)
             end)
          elif type != "string" then "secrets.allow entries must be strings or objects"
          else empty end),
         (if ($key | type) != "string" then "secrets.allow key must be a string"
          elif ($key | test("\\A[A-Za-z_][A-Za-z0-9_]*\\z") | not) then
            "secrets.allow entry \"" + $key + "\" must match ^[A-Za-z_][A-Za-z0-9_]*$"
          else empty end)),
       ([$s.allow[] | if type == "string" then . elif type == "object" then .key else empty end | select(type == "string")]
        | group_by(.)[] | select(length > 1) | "secrets.allow contains duplicate key \"" + .[0] + "\""),
       ($s.allow[] | select(type == "object") | select(.roles | type == "array") | .roles[] | select(type == "string") | . as $role |
        if (($cfg.roles // {}) | has($role)) then empty
        else "secrets.allow roles references unknown role \"" + $role + "\"" end)
     else empty end),
    (if ($s | has("visible_to_roles")) then
       if ($s.visible_to_roles | type) != "array" then "secrets.visible_to_roles must be an array"
       else ($s.visible_to_roles[] | . as $role |
         if type != "string" then "secrets.visible_to_roles entries must be role-name strings"
         elif (($cfg.roles // {}) | has($role)) then empty
         else "secrets.visible_to_roles references unknown role \"" + $role + "\"" end)
       end
     else empty end),
    (if ($s | has("on_missing")) and (($s.on_missing | type) != "string" or (["warn", "fail"] | index($s.on_missing)) == null) then
       "secrets.on_missing must be warn or fail" else empty end),
    (if ($s | has("env_file")) and ($s.env_file | type) != "string" then
       "secrets.env_file must be a string" else empty end)
  end;

def perm_allowed: ["inherit", "default", "manual", "plan", "acceptEdits", "auto", "dontAsk"];

# Keep the independent check in adapters.sh for callers that skip validation.
def dangerous_arg($runtime):
  (split("=")[0]) as $flag |
  . == "bypassPermissions" or . == "--permission-mode=bypassPermissions" or
  ($runtime == "codex" and ($flag | IN("--yolo", "--dangerously-bypass-approvals-and-sandbox", "--dangerously-bypass-hook-trust"))) or
  ($runtime == "claude" and ($flag | IN("--dangerously-skip-permissions", "--allow-dangerously-skip-permissions")));

def ref_name_valid:
  type == "string"
  and test("\\A[A-Za-z0-9][A-Za-z0-9._/-]*\\z")
  and (contains("..") | not)
  and (endswith("/") | not)
  and (endswith(".lock") | not);
def remote_name_valid:
  type == "string"
  and test("\\A[A-Za-z0-9][A-Za-z0-9._-]*\\z");
def target_cwd_valid:
  type == "string"
  and test("\\A[A-Za-z0-9][A-Za-z0-9._/-]*\\z")
  and (contains("..") | not)
  and (endswith("/") | not);
def coordination_vars: ["SESSION_CHAT_TARGET_MESSAGES_DIR", "SESSION_SCHEDULER_HOME", "SESSION_CONTEXT_HOME"];
def harness_engine_vars: [
  "SESSION_WORKSPACE_CONFIG",
  "SESSION_WORKSPACE_PROJECT_ROOT",
  "SESSION_WORKSPACE_PANE_NAME",
  "SESSION_WORKSPACE_ROLE",
  "SESSION_WORKSPACE_PANE_CWD",
  "SESSION_WORKSPACE_HARNESS_MODE",
  "SESSION_WORKSPACE_GUARDS_JSON",
  "SESSION_WORKSPACE_SCOPE_JSON",
  "SESSION_WORKSPACE_READ_PATHS_JSON"
];

[
  # ---- schema_version ----
  (.schema_version as $version |
   if (has("schema_version") | not) or ([1, 2, 3, 4, 5, 6] | index($version)) == null then
     "schema_version must be 1, 2, 3, 4, 5, or 6 (got: " + ((.schema_version // "missing") | tostring) + ")"
   else empty end),

  # ---- structural: unknown/missing keys, one call per object shape ----
  (if (.schema_version == 2 or .schema_version == 3 or (.schema_version == 4 or .schema_version == 5 or .schema_version == 6)) then
     chk(.; (["schema_version", "project", "runtimes", "roles", "stores", "env", "secrets", "sessions", "behavior", "browser", "harness"] + (if (.schema_version == 4 or .schema_version == 5 or .schema_version == 6) then ["orchestration"] else [] end) + (if (.schema_version == 5 or .schema_version == 6) then ["environments", "browsers"] else [] end) + (if .schema_version == 6 then ["peers"] else [] end)); ["project", "runtimes", "roles", "stores", "sessions"]; "top-level")
   else
     chk(.; ["schema_version", "project", "runtimes", "roles", "stores", "env", "secrets", "sessions", "behavior", "browser"]; ["project", "runtimes", "roles", "stores", "sessions"]; "top-level")
   end),
  (if (.schema_version == 2 or .schema_version == 3 or (.schema_version == 4 or .schema_version == 5 or .schema_version == 6)) and has("harness") then
     chk(.harness; (if (.schema_version == 3 or (.schema_version == 4 or .schema_version == 5 or .schema_version == 6)) then ["enabled", "profile", "roles", "gates", "guards"] else ["enabled", "profile", "roles", "gates"] end); ["enabled"]; "harness")
   else empty end),
  (if (.schema_version == 2 or .schema_version == 3 or (.schema_version == 4 or .schema_version == 5 or .schema_version == 6)) and (.harness.enabled // false) == true then
     chk(.harness; (if (.schema_version == 3 or (.schema_version == 4 or .schema_version == 5 or .schema_version == 6)) then ["enabled", "profile", "roles", "gates", "guards"] else ["enabled", "profile", "roles", "gates"] end); ["enabled", "roles", "gates"]; "harness"),
     chk(.harness.roles // {}; ["orchestrator", "executor", "reviewer"]; ["orchestrator", "executor", "reviewer"]; "harness.roles"),
     chk(.harness.gates // {}; ["plan_review_ttl_minutes", "audit_ttl_minutes"]; ["plan_review_ttl_minutes", "audit_ttl_minutes"]; "harness.gates")
   else empty end),
  (if (.schema_version == 3 or (.schema_version == 4 or .schema_version == 5 or .schema_version == 6)) and (.harness.enabled // false) == true and (.harness | has("guards")) then
     chk(.harness.guards; ["protected_files", "orchestrator", "lifecycle", "workspace_health"]; []; "harness.guards"),
     (if (.harness.guards | has("protected_files")) then
        chk(.harness.guards.protected_files; ["profile", "extra_basenames"]; ["profile"]; "harness.guards.protected_files")
      else empty end),
     (if (.harness.guards | has("orchestrator")) then
        chk(.harness.guards.orchestrator; ["deny_child_chdir"]; []; "harness.guards.orchestrator")
      else empty end),
     (if (.harness.guards | has("lifecycle")) then
        chk(.harness.guards.lifecycle; ["session_reminder", "prompt_reminder"]; []; "harness.guards.lifecycle")
      else empty end),
     (if (.harness.guards | has("workspace_health")) then
        chk(.harness.guards.workspace_health; ["warn_root_dirty", "warn_missing_panes", "branch_ahead"]; []; "harness.guards.workspace_health"),
        (if (.harness.guards.workspace_health | has("branch_ahead")) then
           chk(.harness.guards.workspace_health.branch_ahead; ["base", "release"]; ["base", "release"]; "harness.guards.workspace_health.branch_ahead")
         else empty end)
      else empty end)
   else empty end),
  (if (.schema_version == 4 or .schema_version == 5 or .schema_version == 6) and has("orchestration") then
     chk(.orchestration; (["enabled", "profile", "targets"] + (if .peers.advisory == true then ["gates"] else [] end)); ["enabled"]; "orchestration"),
     (if (.orchestration | type) == "object" and (.orchestration.enabled // false) == true then
        chk(.orchestration; (["enabled", "profile", "targets"] + (if .peers.advisory == true then ["gates"] else [] end)); ["enabled", "profile", "targets"]; "orchestration"),
        (if (.orchestration.targets | type) == "array" then
         ((.orchestration.targets // []) | to_entries[] | . as $t |
          chk($t.value; ["id", "cwd", "remote", "work_branch", "release_branch", "deploy"]; ["id", "cwd", "remote", "work_branch", "release_branch", "deploy"]; "orchestration.targets[" + ($t.key | tostring) + "]"),
          (if ($t.value | type) == "object" then
             chk($t.value.deploy // {}; ["strategy", "align_work_after_release"]; ["strategy"]; "orchestration.targets[" + ($t.key | tostring) + "].deploy")
           else empty end))
         else empty end)
      else empty end)
   else empty end),
  # ---- schema-v6 peer orchestrators. Shape only; workspace-v5.py checks the
  #      sessions, panes and environments against the expanded config. ----
  (if .schema_version == 6 and has("peers") then
     chk(.peers; (["session", "limits", "advisory"] + (if (try .peers.advisory) == true then ["models", "efforts", "defaults", "workers", "lead", "knowledge", "notifications"] else [] end)); ["session"]; "peers"),
     (if (.peers | type) == "object" then
        .peers as $peers |
        (if ($peers | has("session")) and (($peers.session | type) != "string" or ($peers.session | length) == 0) then
           "peers.session must be a non-empty string"
         else empty end),
        (if $peers | has("limits") then
           chk($peers.limits; ["orchestrators", "workers_per_orchestrator"]; []; "peers.limits"),
           (if ($peers.limits | type) == "object" then
              ($peers.limits | to_entries[] | select(.key == "orchestrators" or .key == "workers_per_orchestrator")
               | select((.value | type) != "number" or (.value | floor) != .value or .value < 1)
               | "peers.limits." + .key + " must be an integer >= 1")
            else empty end)
         else empty end),
        (if (.harness.enabled // false) != true and $peers.advisory != true then
           "peers requires harness.enabled=true"
         else empty end),
        (if ((.environments // null) | type) != "array" or (.environments | length) == 0 then
           "peers requires a non-empty environments array"
         else empty end),
        (if ($peers.session | type) == "string" then
           ([(.sessions // [])[] | select(type == "object" and (has("instance") | not)) | .id
             | select(type == "string" and startswith($peers.session + "-") and (.[($peers.session | length) + 1:] | test("\\A[0-9]+\\z")))]
            | .[] | "session " + . + ": ids of the form \"" + $peers.session + "-<number>\" are reserved for peer orchestrator sessions")
         else empty end),
        ((.env.groups // {}) | to_entries[] | select((.value | type) == "object" and ((.value.values // {}) | type) == "object" and ((.value.values // {}) | has("XDG_STATE_HOME")))
         | "env.groups." + .key + ".values must not set XDG_STATE_HOME: the engine pins it when peers is configured")
      else empty end)
   else empty end),

  chk(.project // {}; ["id", "display_name", "root"]; ["id", "root"]; "project"),
  chk(.stores // {}; ["base", "pin", "overrides", "memory"]; ["pin"]; "stores"),
  chk(.stores.memory // {}; ["mode", "root", "shard"]; []; "stores.memory"),
  chk(.stores.memory.shard // {}; ["strip_prefix", "strip_suffixes", "fallback"]; []; "stores.memory.shard"),
  chk(.env // {}; ["groups", "pane_name_aliases"]; []; "env"),
  chk(.secrets // {}; ["env_file", "allow", "visible_to_roles", "on_missing"]; []; "secrets"),
  chk(.behavior // {}; ["default_start_target", "attach", "stop_scope", "save_before_stop", "session_chat_helper", "claude_session_names"]; []; "behavior"),
  (.behavior | objects | select(has("claude_session_names") and (.claude_session_names | type) != "boolean")
   | "behavior.claude_session_names must be a boolean"),
  chk(.behavior.session_chat_helper // {}; ["resolve", "on_missing"]; []; "behavior.session_chat_helper"),
  (if has("browser") then chk(.browser; ["session_id", "pane_name", "port", "chrome_program", "mcp_package", "mcp_server_name", "mcp_port"]; ["session_id", "port", "chrome_program", "mcp_package"]; "browser") else empty end),

  # JSON Schema is reference-only, so enforce the basic scalar/cardinality
  # contracts that the engine consumes directly here as well.
  (if (.project | has("display_name")) and (.project.display_name | type) != "string" then
     "project.display_name must be a string"
   else empty end),
  (if (.sessions | type) != "array" or (.sessions | length) < 1 then
     "sessions must be a non-empty array"
   else empty end),
  ((.sessions // [])[] | . as $s |
    if ($s | has("window_index")) and (($s.window_index | type) != "number" or ($s.window_index | floor) != $s.window_index or $s.window_index < 0) then
      "session " + (($s.id // "?") | tostring) + ": window_index must be an integer >= 0"
    else empty end),

  ((.runtimes // {}) | to_entries[] | . as $e |
    chk($e.value; ["program", "args"]; ["program"]; "runtimes." + $e.key),
    ($e.value | objects | select(has("args")) |
     if (.args | type) != "array" or any(.args[]; type != "string" or index("\u0000") != null) then
       "runtimes." + $e.key + ".args must be an array of strings without NUL"
     elif any(.args[]; dangerous_arg($e.key)) then
       "runtimes." + $e.key + ".args contains a dangerous flag"
     else empty end)),

  ((.roles // {}) | to_entries[] | . as $e | (
    chk($e.value; ["runtime", "agent", "grants", "env_group"]; ["runtime"]; "roles." + $e.key),
    chk($e.value.agent // {}; ["model", "effort", "profile", "permission_mode"]; []; "roles." + $e.key + ".agent")
  )),

  ((.env.groups // {}) | to_entries[] | . as $e |
    chk($e.value; ["values", "pin_to_session"]; ["values"]; "env.groups." + $e.key)),

  (. as $cfg | (.sessions // []) | to_entries[] | . as $s | ($s.value.id // ("sessions[" + ($s.key | tostring) + "]")) as $slabel | (
    chk($s.value; (["id", "name", "window_index", "layout", "retain_layout", "panes"] + (if $cfg.schema_version == 6 then ["instance"] else [] end)); ["id", "name", "panes"]; "sessions." + $slabel),
    chk($s.value.layout // {}; ["kind", "name", "only_when_fresh", "mask_after_split_hook", "nodes", "pane_order"]; ($s.value.layout | if . then ["kind"] else [] end); "sessions." + $slabel + ".layout"),
    (($s.value.layout.nodes // []) | to_entries[] | . as $n |
      chk($n.value; ["id", "from", "dir", "percent"]; ["id"]; "sessions." + $slabel + ".layout.nodes[" + ($n.key | tostring) + "]")),
    (($s.value.panes // []) | to_entries[] | . as $p | ($p.value.name // ("panes[" + ($p.key | tostring) + "]")) as $plabel | (
      chk($p.value; (["name", "role", "cwd", "optional", "command", "port", "agent", "read_paths", "idle_stop_minutes", "idle_activity", "launch"] + (if ($cfg.schema_version == 5 or $cfg.schema_version == 6) then ["runtime"] else [] end) + (if $cfg.schema_version == 6 then ["worker"] else [] end)); ["name", "role"]; "sessions." + $slabel + ".panes." + $plabel),
      chk($p.value.agent // {}; ["model", "effort", "profile", "permission_mode"]; []; "sessions." + $slabel + ".panes." + $plabel + ".agent")
    ))
  )),

  # Versioned roles, topology and review windows are configuration metadata.
  (if (.schema_version == 2 or .schema_version == 3 or (.schema_version == 4 or .schema_version == 5 or .schema_version == 6)) and has("harness") then
     (if (.harness.enabled | type) != "boolean" then
        "harness.enabled must be a boolean"
      else empty end),
     (if (.harness.enabled // false) == false and ((.harness | keys) - (if (try .peers.advisory) == true then ["enabled", "roles"] else ["enabled"] end) | length) != 0 then
        "harness.enabled=false must not include mode, profile, roles, gates, or guards"
      else empty end)
   else empty end),
  (if (.schema_version == 2 or .schema_version == 3 or (.schema_version == 4 or .schema_version == 5 or .schema_version == 6)) and (.harness.enabled // false) == true then
     .harness as $h |
     (($h.roles // {}) as $hr |
       ([($hr.orchestrator // null), ($hr.executor // null), ($hr.reviewer // null)] | map(select(type == "string" and length > 0))) as $role_values |
       (if $role_values | length != 3 then
          "harness.roles values must be non-empty strings"
        elif ($role_values | unique | length) != 3 then
          "harness.roles orchestrator, executor, and reviewer must name three distinct roles"
        else empty end),
       (($role_values[]) as $role_name |
         if $role_name == "service" then
           "harness.roles must not use the reserved service role"
         elif ((.roles // {}) | has($role_name)) | not then
           "harness.roles references unknown role \"" + $role_name + "\""
         elif (. as $cfg | any((.sessions // [])[] | (.panes // [])[]; .role == $role_name and pane_runtime($cfg; .) == "shell")) then
           "harness role \"" + $role_name + "\" must not use the built-in shell runtime"
         else empty end),
       # Under peers the orchestrator, executor and reviewer counts and pairings
       # are checked in workspace-v5.py against the whole expanded fleet.
       (if (.schema_version == 6 and has("peers")) then empty else ([.sessions[] | .panes[]] as $panes |
         ([ $panes[] | select(.role == $hr.orchestrator) ] | length) as $orchestrators |
         ([ $panes[] | select(.role == $hr.executor) ] | length) as $executors |
         ([ $panes[] | select(.role == $hr.reviewer) ] | length) as $reviewers |
         (if (if (.schema_version == 5 or .schema_version == 6) and ((.environments // []) | length) > 0 then
            ([.environments[] | select(has("orchestrator"))] | length) as $bound |
            ($orchestrators < $bound or $orchestrators > ($bound + 1))
          else $orchestrators != 1 end) then
            "enabled harness requires exactly one orchestrator pane (got: " + ($orchestrators | tostring) + ")"
          else empty end),
         (if $executors < 1 then
            "enabled harness requires at least one executor pane"
          else empty end),
         (if $reviewers < 1 then
            "enabled harness requires at least one reviewer pane"
          else empty end),
         ($panes[] | select(.role == $hr.executor) as $executor |
           if (($executor.cwd // "") | type) != "string" or ($executor.cwd // "") == "" or ($executor.cwd == ".") then
             "harness executor pane " + ($executor.name // "?") + " must declare a non-dot cwd"
           else
             ([ $panes[] | select(.role == $hr.reviewer and (.cwd // null) == $executor.cwd) ] | length) as $matches |
             if $matches != 1 then
               "harness executor pane " + ($executor.name // "?") + " must have exactly one reviewer pane with cwd \"" + $executor.cwd + "\" (got: " + ($matches | tostring) + ")"
             else empty end
           end),
         ($panes[] | select(.role == $hr.reviewer) as $reviewer |
           if (($reviewer.cwd // "") | type) != "string" or ($reviewer.cwd // "") == "" or ($reviewer.cwd == ".") then
             "harness reviewer pane " + ($reviewer.name // "?") + " must declare a non-dot cwd"
           else
             ([ $panes[] | select(.role == $hr.executor and (.cwd // null) == $reviewer.cwd) ] | length) as $matches |
             if $matches != 1 then
               "harness reviewer pane " + ($reviewer.name // "?") + " must have exactly one executor pane with cwd \"" + $reviewer.cwd + "\" (got: " + ($matches | tostring) + ")"
             else empty end
           end)
        ) end)
     ),
     (($h.gates.plan_review_ttl_minutes // null) as $ttl |
       if ($ttl | type) != "number" or ($ttl | floor) != $ttl or $ttl < 1 or $ttl > 1440 then
         "harness.gates.plan_review_ttl_minutes must be an integer in 1..1440"
       else empty end),
     (($h.gates.audit_ttl_minutes // null) as $ttl |
       if ($ttl | type) != "number" or ($ttl | floor) != $ttl or $ttl < 1 or $ttl > 1440 then
         "harness.gates.audit_ttl_minutes must be an integer in 1..1440"
       else empty end)
   else empty end),

  # ---- Schema-v3 notices. Retired guards remain valid legacy inputs. ----
  (if (.schema_version == 3 or (.schema_version == 4 or .schema_version == 5 or .schema_version == 6)) and (.harness.enabled // false) == true and (.harness | has("guards")) then
     (.harness.guards // {}) as $g |
     (if ($g | type) != "object" then
        "harness.guards must be an object"
      else empty end),
     (if ($g.protected_files // null) != null then
        (if $g.protected_files.profile != "credentials-lockfiles-v1" then
           "harness.guards.protected_files.profile must be credentials-lockfiles-v1"
         else empty end),
        (if ($g.protected_files | has("extra_basenames")) and ($g.protected_files.extra_basenames | type) != "array" then
           "harness.guards.protected_files.extra_basenames must be an array"
         else
           (($g.protected_files.extra_basenames // [])[] as $name |
             if ($name | type) != "string" or ($name | test("\\A[A-Za-z0-9][A-Za-z0-9._-]{0,127}\\z") | not) then
               "harness.guards.protected_files.extra_basenames entry must match ^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$: " + ($name | tostring)
             else empty end),
           (if (($g.protected_files.extra_basenames // []) | unique | length) != (($g.protected_files.extra_basenames // []) | length) then
              "harness.guards.protected_files.extra_basenames must not contain duplicates"
            else empty end)
         end)
      else empty end),
     (if ($g.orchestrator // null) != null then
        (if ($g.orchestrator | has("deny_child_chdir")) and ($g.orchestrator.deny_child_chdir | type) != "boolean" then
           "harness.guards.orchestrator.deny_child_chdir must be a boolean"
         else empty end)
      else empty end),
     (if ($g.lifecycle // null) != null then
        (if ($g.lifecycle | has("session_reminder")) and ($g.lifecycle.session_reminder | type) != "boolean" then
           "harness.guards.lifecycle.session_reminder must be a boolean"
         else empty end),
        (if ($g.lifecycle | has("prompt_reminder")) and ($g.lifecycle.prompt_reminder | type) != "boolean" then
           "harness.guards.lifecycle.prompt_reminder must be a boolean"
         else empty end)
      else empty end),
     (if ($g.workspace_health // null) != null then
        (if ($g.workspace_health | has("warn_root_dirty")) and ($g.workspace_health.warn_root_dirty | type) != "boolean" then
           "harness.guards.workspace_health.warn_root_dirty must be a boolean"
         else empty end),
        (if ($g.workspace_health | has("warn_missing_panes")) and ($g.workspace_health.warn_missing_panes | type) != "boolean" then
           "harness.guards.workspace_health.warn_missing_panes must be a boolean"
         else empty end),
        (if ($g.workspace_health.branch_ahead // null) != null then
           ($g.workspace_health.branch_ahead as $b |
             (if ($b.base | ref_name_valid | not) then
                "harness.guards.workspace_health.branch_ahead.base is not a safe literal ref name: " + (($b.base // "missing") | tostring)
              else empty end),
             (if ($b.release | ref_name_valid | not) then
                "harness.guards.workspace_health.branch_ahead.release is not a safe literal ref name: " + (($b.release // "missing") | tostring)
              else empty end),
             (if ($b.base | type) == "string" and ($b.release | type) == "string" and $b.base == $b.release then
                "harness.guards.workspace_health.branch_ahead base and release must be distinct"
              else empty end))
         else empty end)
      else empty end)
   elif (.schema_version == 3 or (.schema_version == 4 or .schema_version == 5 or .schema_version == 6)) and has("harness") and (.harness | has("guards")) and (.harness.enabled // false) != true then
     "harness.guards requires harness.enabled=true"
   else empty end),

  # ---- schema-v4 reviewed orchestration. Configuration names only literal
  #      coordinates; the workspace-orchestrator skill owns the immutable
  #      review, confirmation, executor-locus, and Git safety gates. ----
  (if (.schema_version == 4 or .schema_version == 5 or .schema_version == 6) and has("orchestration") and (.orchestration | type) == "object" then
     .orchestration as $o |
     (if ($o.enabled | type) != "boolean" then
        "orchestration.enabled must be a boolean"
      else empty end),
     (if ($o.enabled // false) == false and (($o | keys) - ["enabled"] | length) != 0 then
        "orchestration.enabled=false must not include profile or targets"
      else empty end),
     (if ($o.enabled // false) == true then
        (if $o.profile != "reviewed-git-v1" then
           "orchestration.profile must be reviewed-git-v1"
         else empty end),
        (if .peers.advisory != true and (.harness.enabled // false) != true then
           "enabled orchestration requires a versioned role map with harness.enabled=true"
         else empty end),
        (if ((.stores.pin // []) | index("messages")) == null or ((.stores.pin // []) | index("scheduler")) == null then
           "enabled orchestration requires stores.pin to include messages and scheduler"
         else empty end),
        (if ($o.targets | type) != "array" or ($o.targets | length) < 1 then
           "orchestration.targets must be a non-empty array"
         else empty end),
        (if ($o.targets | type) == "array" then (($o.targets // [])[] as $t | select(($t | type) == "object") |
          (if ($t.id | type) != "string" or ($t.id | test("\\A[a-z0-9][a-z0-9-]*\\z") | not) then
             "orchestration target id must match ^[a-z0-9][a-z0-9-]*$: " + (($t.id // "missing") | tostring)
           else empty end),
          (if .peers.advisory == true then
             (if any(.environments[]; .id == $t.id and .cwd == $t.cwd) then empty
              else "reviewed_git target must match its configured repository" end)
           elif ($t.cwd | target_cwd_valid | not) or $t.cwd == "." then
             "orchestration target " + (($t.id // "?") | tostring) + " cwd must be a safe relative, non-dot child cwd"
           else empty end),
          (if ($t.remote | remote_name_valid | not) then
             "orchestration target " + (($t.id // "?") | tostring) + " remote must match ^[A-Za-z0-9][A-Za-z0-9._-]*$: " + (($t.remote // "missing") | tostring)
           else empty end),
          (if ($t.work_branch | ref_name_valid | not) then
             "orchestration target " + (($t.id // "?") | tostring) + " work_branch is not a safe literal ref name: " + (($t.work_branch // "missing") | tostring)
           else empty end),
          (if ($t.release_branch | ref_name_valid | not) then
             "orchestration target " + (($t.id // "?") | tostring) + " release_branch is not a safe literal ref name: " + (($t.release_branch // "missing") | tostring)
           else empty end),
          (if ($t.work_branch | type) == "string" and ($t.release_branch | type) == "string" and $t.work_branch == $t.release_branch then
             "orchestration target " + (($t.id // "?") | tostring) + " work_branch and release_branch must be distinct"
           else empty end),
          (if ($t.deploy | type) == "object" then
             (if ($t.deploy.strategy | IN("merge-no-ff-v1", "ff-only-v1") | not) then
                "orchestration target " + (($t.id // "?") | tostring) + " deploy.strategy must be merge-no-ff-v1 or ff-only-v1"
              else empty end),
             (if ($t.deploy | has("align_work_after_release")) and ($t.deploy.align_work_after_release | type) != "boolean" then
                "orchestration target " + (($t.id // "?") | tostring) + " deploy.align_work_after_release must be a boolean"
              elif $t.deploy.strategy == "ff-only-v1" and $t.deploy.align_work_after_release == true then
                "orchestration target " + (($t.id // "?") | tostring) + " cannot set align_work_after_release=true with ff-only-v1"
              else empty end)
           else empty end),
          (if (.schema_version == 6 and has("peers")) then empty
           elif (.harness | type) == "object" and (.harness.roles | type) == "object" then
             (.harness.roles as $hr |
              [.sessions[] | .panes[]] as $panes |
              ([ $panes[] | select(.role == $hr.executor and (.cwd // null) == $t.cwd) ] | length) as $executors |
              ([ $panes[] | select(.role == $hr.reviewer and (.cwd // null) == $t.cwd) ] | length) as $reviewers |
              (if $executors != 1 or $reviewers != 1 then
                 "orchestration target " + (($t.id // "?") | tostring) + " cwd must exactly match one configured executor and reviewer pair (executors=" + ($executors | tostring) + ", reviewers=" + ($reviewers | tostring) + ")"
               else empty end))
           else empty end)) else empty end),
        (if ($o.targets | type) == "array" and (($o.targets | map(select(type == "object") | .id)) | unique | length) != (($o.targets | map(select(type == "object"))) | length) then
           "orchestration.targets ids must be unique"
         else empty end),
        (if ($o.targets | type) == "array" and (($o.targets | map(select(type == "object") | .cwd)) | unique | length) != (($o.targets | map(select(type == "object"))) | length) then
           "orchestration.targets cwd values must be unique"
         else empty end)
      else empty end)
   else empty end),

  # ---- opt-in idle stop: an integer window on a service pane that has
  #      something to observe -- its own port (a dev server) or the DevTools
  #      port (the browser pane, which must omit port). Any schema version.
  #      idle_activity picks what counts as use on such a pane: unique values
  #      from "connections" and "output", never on the browser pane (Chrome
  #      writes to its pane on its own). ----
  (. as $cfg
   | ([$cfg.browser?, $cfg.browsers[]? | select(. != null) | . as $b
       | {session_id: $b.session_id,
          pane: ($b.pane_name // ([($cfg.sessions // [])[] | select(.id == $b.session_id) | (.panes // [])[].name] | if length == 1 then .[0] else null end))}]) as $browser_panes
   | ($cfg.sessions // [])[] | . as $s | ($s.panes // [])[] | . as $p
   | select($p | type == "object" and (has("idle_stop_minutes") or has("idle_activity")))
   | any($browser_panes[]; .session_id == $s.id and .pane == $p.name) as $is_browser
   | ("pane " + (($p.name // "?") | tostring) + ": ") as $pl
   | (if $p | has("idle_stop_minutes") then
        ($pl + "idle_stop_minutes") as $l
        | ($p.idle_stop_minutes) as $m
        | if ($m | type) != "number" or ($m | floor) != $m or $m < 1 or $m > 1440 then
            $l + " must be an integer in 1..1440"
          elif ($p.role // "") != "service" then
            $l + " applies only to service panes (role \"service\"), not role \"" + (($p.role // "") | tostring) + "\""
          elif ($p | has("port")) | not then
            (if $is_browser then empty
             else $l + " needs a port to watch: set the pane's port (dev server) or select it as the browser pane" end)
          else empty end
      else empty end),
     (if $p | has("idle_activity") then
        ($pl + "idle_activity") as $l
        | ($p.idle_activity) as $a
        | if ($a | type) != "array" or ($a | length) == 0 then
            $l + " must be a non-empty array of \"connections\" and/or \"output\""
          elif any($a[]; . as $v | ["connections", "output"] | any(. == $v) | not) then
            $l + " has an unknown signal " + ([$a[] | . as $v | select(["connections", "output"] | any(. == $v) | not)][0] | tojson) + " (allowed: \"connections\", \"output\")"
          elif ($a | unique | length) != ($a | length) then
            $l + " lists " + ([$a[] as $v | select([$a[] | select(. == $v)] | length > 1) | $v][0] | tojson) + " more than once"
          elif ($p | has("idle_stop_minutes")) | not then
            $l + " needs idle_stop_minutes on the same pane: it only chooses what keeps an idle-stop pane up"
          elif ($p.role // "") != "service" then
            $l + " applies only to service panes (role \"service\"), not role \"" + (($p.role // "") | tostring) + "\""
          elif $is_browser then
            $l + " is not allowed on the browser pane: Chrome writes to its pane on its own, and the browser's idle stop counts CDP commands"
          else empty end
      else empty end)),

  # ---- on-demand workers: launch "on_demand" keeps an active-harness
  #      executor or reviewer pane out of a full start/reconcile, so the
  #      orchestrator starts and stops it with `--pane` when it needs it.
  #      Only the two worker roles (never the orchestrator, a service or a
  #      non-harness pane), and never in a split_tree session, whose layout
  #      builds every node at once. ----
  (. as $cfg
   | ($cfg.sessions // [])[] | . as $s | ($s.panes // [])[] | . as $p
   | select($p | type == "object" and has("launch"))
   | ("pane " + (($p.name // "?") | tostring) + ": launch") as $l
   | if ($p.launch | type) != "string" or (["always", "on_demand"] | index($p.launch)) == null then
       $l + " must be \"always\" or \"on_demand\""
     elif $p.launch == "always" then empty
     elif (([2, 3, 4, 5, 6] | index($cfg.schema_version)) == null) or (($cfg.harness.enabled // false) != true and $cfg.peers.advisory != true) then
       $l + " \"on_demand\" needs schema_version 2-6 with harness.enabled true: the orchestrator starts on-demand workers"
     elif ([$cfg.harness.roles.executor, $cfg.harness.roles.reviewer] | index($p.role)) == null then
       $l + " \"on_demand\" applies only to the harness executor or reviewer role, not role \"" + (($p.role // "") | tostring) + "\""
     elif ($s.layout.kind // "standard") == "split_tree" then
       $l + " \"on_demand\" is not supported in a split_tree session (" + (($s.id // "?") | tostring) + "): its layout builds every pane at once; use a standard layout"
     else empty end),

  # ---- commands must be argv arrays, never a command string ----
  ((.sessions // [])[] | (.panes // [])[] | . as $p |
    if ($p | has("command")) then
      (if ($p.command | type) == "string" then
         "pane " + ($p.name // "?") + ": command must be an argv array, not a string (got: \"" + $p.command + "\")"
       elif ($p.command | type) != "array" then
         "pane " + ($p.name // "?") + ": command must be an argv array (got type: " + ($p.command | type) + ")"
       else empty end)
    else empty end),

  # ---- project.id charset (also documented as a pattern in
  #      workspace.schema.json, but the hand-rolled jq validator never
  #      enforced it -- project.id is used to build on-disk state-dir paths
  #      (sw_project_state_dir/sw_layout_file) and is spliced into session/
  #      pane names via ${PROJECT_ID} interpolation, so an unrestricted value
  #      is a path-construction and downstream-charset hole) ----
  ((.project.id // "") as $pid |
    if ($pid | test("\\A[a-z0-9][a-z0-9-]*\\z") | not) then
      "project.id has invalid characters (must match ^[a-z0-9][a-z0-9-]*$): " + $pid
    else empty end),

  # ---- session id charset -- session.id (distinct from session.name) is
  #      used verbatim to build the on-disk layout-cache filename
  #      (sw_layout_file: "<state-dir>/layouts/<id>.layout"); an unrestricted
  #      id could otherwise inject "/" and escape the layouts directory ----
  ((.sessions // [])[] | . as $s | ($s.id // "") as $sid |
    if ($sid | test("\\A[A-Za-z0-9._-]+\\z") | not) then
      "session id has invalid characters (allowed: A-Za-z0-9._-): " + $sid
    else empty end),

  # ---- first-class Chrome DevTools browser integration ----
  (if has("browser") then
    .browser as $b |
    ([.sessions[] | select(.id == $b.session_id)] | length) as $matches |
    (if ($b.session_id | type) != "string" or ($b.session_id | test("\\A[A-Za-z0-9._-]+\\z") | not) then
       "browser.session_id must match ^[A-Za-z0-9._-]+$"
     elif $matches != 1 then
       "browser.session_id must reference exactly one sessions[].id (got: " + ($b.session_id | tostring) + ")"
     else empty end),
    (if ($b.port | type) != "number" or ($b.port | floor) != $b.port or $b.port < 1 or $b.port > 65535 then
       "browser.port must be an integer in 1..65535"
     else empty end),
    (if ($b | has("mcp_port")) and
        (($b.mcp_port | type) != "number" or ($b.mcp_port | floor) != $b.mcp_port or
         $b.mcp_port < 1 or $b.mcp_port > 65535 or $b.mcp_port == $b.port or
         any(.sessions[].panes[]; .port == $b.mcp_port)) then
       "browser.mcp_port must be a distinct integer in 1..65535"
     else empty end),
    (if ($b.chrome_program | type) != "string" or ($b.chrome_program | length) == 0 or ($b.chrome_program | test("[\\r\\n]")) then
       "browser.chrome_program must be a non-empty single-line string"
     else empty end),
    (if ($b.mcp_package | type) != "string" or ($b.mcp_package | test("\\Achrome-devtools-mcp@[0-9]+\\.[0-9]+\\.[0-9]+([-.][A-Za-z0-9.]+)?\\z") | not) then
       "browser.mcp_package must pin an exact version such as chrome-devtools-mcp@1.2.3"
     else empty end),
    (($b.mcp_server_name // "chrome-devtools") as $n |
      if ($n | type) != "string" or ($n | test("\\A[A-Za-z0-9_-]+\\z") | not) then
        "browser.mcp_server_name must match ^[A-Za-z0-9_-]+$"
      else empty end),
    # browser.pane_name selects the Chrome pane inside browser.session_id. It is
    # compared post-interpolation (config.sh resolves ${PROJECT_ID} in every
    # string value, so it matches sessions[].panes[].name on equal terms) and
    # must name exactly one pane of that session. A one-pane session may omit
    # it and binds its sole pane (the pre-0.5.1 contract).
    (if ($b | has("pane_name")) and (($b.pane_name | type) != "string" or ($b.pane_name | test("\\A[A-Za-z0-9._-]+\\z") | not)) then
       "browser.pane_name must match ^[A-Za-z0-9._-]+$ (got: " + ($b.pane_name | tostring) + ")"
     else empty end),
    (if $matches == 1 then
       (.sessions[] | select(.id == $b.session_id)) as $s |
       ($s.panes // []) as $panes |
       (if ($b | has("pane_name")) then
          (if ($b.pane_name | type) == "string" and ($b.pane_name | test("\\A[A-Za-z0-9._-]+\\z")) then
             ([$panes[] | select(.name == $b.pane_name)] | length) as $selected |
             (if $selected == 0 then
                ([.sessions[] | select(.id != $b.session_id) | select(any((.panes // [])[]; .name == $b.pane_name)) | .id] | join(", ")) as $foreign |
                (if $foreign != "" then
                   "browser.pane_name " + $b.pane_name + " belongs to session " + $foreign + ", not to browser.session_id " + $b.session_id
                 else
                   "browser.pane_name " + $b.pane_name + " does not match any pane in browser session " + $b.session_id
                 end)
              elif $selected > 1 then
                "browser.pane_name " + $b.pane_name + " must match exactly one pane in browser session " + $b.session_id + " (got: " + ($selected | tostring) + ")"
              else empty end)
           else empty end)
        elif ($panes | length) != 1 then
          "browser session " + $b.session_id + " has " + ($panes | length | tostring) + " panes; set browser.pane_name to select the Chrome pane (it may be omitted only for a one-pane session)"
        else empty end),
       (if ($b | has("pane_name")) then ([$panes[] | select(.name == $b.pane_name)] | .[0] // null)
        elif ($panes | length) == 1 then $panes[0]
        else null end) as $p |
       (if $p != null then
          (if $p.role != "service" then "browser session pane role must be named service so --no-services remains authoritative" else empty end),
          (if ($p.optional // false) then "browser session pane must not be optional" else empty end),
          (if ($p | has("command")) then "browser session pane must omit command; session-workspace derives the Chrome argv" else empty end),
          (if ($p | has("port")) then "browser session pane must omit port; use browser.port as the single source of truth" else empty end),
          (pane_runtime(.; $p) as $rt | if $rt != "shell" then "browser session pane role must use the built-in shell runtime" else empty end)
        else empty end)
     else empty end),
    ([.sessions[] | .panes[] | select(has("port")) | .port] | index($b.port)) as $port_collision |
    (if $port_collision != null then "browser.port duplicates an explicit sessions[].panes[].port" else empty end)
   else empty end),

  # ---- session/pane name uniqueness (post-interpolation) + charset ----
  ([(.sessions // [])[] | .name] as $snames | (
    (($snames | group_by(.) | map(select(length > 1) | .[0]))[] | "duplicate session name after resolution: " + .),
    ($snames[] | select(test("\\A[A-Za-z0-9._-]+\\z") | not) | "session name has invalid characters (allowed: A-Za-z0-9._-): " + .)
  )),
  ([(.sessions // [])[] | (.panes // [])[] | .name] as $pnames | (
    (($pnames | group_by(.) | map(select(length > 1) | .[0]))[] | "duplicate pane name after resolution: " + .),
    ($pnames[] | select(test("\\A[A-Za-z0-9._-]+\\z") | not) | "pane name has invalid characters (allowed: A-Za-z0-9._-): " + .)
  )),

  # ---- split_tree layout: node sequencing, percent range, pane_order ----
  ((.sessions // [])[] | . as $s | ($s.id // $s.name // "?") as $slabel |
    ($s.layout // {}) as $lay |
    if ($lay.kind // "") == "split_tree" then
      (
        (($lay.nodes // [] | map(.id)) as $ids |
          if ($ids | unique | length) != ($ids | length) then
            "session " + $slabel + ": layout.nodes ids must be unique"
          else empty end),
        (($lay.nodes // []) | reduce .[] as $n
          ({seen: [], errs: []};
            if (.seen | length) == 0 then
              if ($n | has("from")) then
                {seen: (.seen + [$n.id]), errs: (.errs + ["session " + $slabel + ": first split_tree node (" + $n.id + ") must not have \"from\" (it is the root pane)"])}
              else
                {seen: (.seen + [$n.id]), errs: .errs}
              end
            else
              (if ($n | has("from") | not) then
                 {seen: (.seen + [$n.id]), errs: (.errs + ["session " + $slabel + ": split_tree node " + $n.id + " is missing \"from\""])}
               elif (.seen | index($n.from)) == null then
                 {seen: (.seen + [$n.id]), errs: (.errs + ["session " + $slabel + ": split_tree node " + $n.id + " references from=\"" + ($n.from // "") + "\" which does not exist earlier in nodes[]"])}
               elif (($n.percent // 0) < 1 or ($n.percent // 0) > 99) then
                 {seen: (.seen + [$n.id]), errs: (.errs + ["session " + $slabel + ": split_tree node " + $n.id + " percent must be 1..99 (got: " + (($n.percent // "missing") | tostring) + ")"])}
               else
                 {seen: (.seen + [$n.id]), errs: .errs}
               end)
            end) | .errs[]),
        (($lay.nodes // [] | map(.id)) as $ids | ($lay.pane_order // []) as $order |
          if ((($ids - $order) + ($order - $ids)) | length) > 0 or (($order | length) != ($ids | length)) then
            "session " + $slabel + ": layout.pane_order must be a permutation of the split_tree node ids " + ($ids | tostring) + " (got: " + ($order | tostring) + ")"
          else empty end),
        ((($lay.pane_order // []) | length) as $ol | (($s.panes // []) | length) as $pl |
          if $ol != $pl then
            "session " + $slabel + ": layout.pane_order length (" + ($ol | tostring) + ") must equal panes.length (" + ($pl | tostring) + ")"
          else empty end)
      )
    else empty end),

  # Empty bases form "/store"; empty overrides disagree with shell defaults.
  (.stores | objects | select(has("base")) | .base |
    select(valid_store_path | not) | "stores.base must be a nonempty path without control characters"),
  (.stores.overrides | objects | to_entries[] |
    select(.value | valid_store_path | not) |
    "stores.overrides." + .key + " must be a nonempty path without control characters"),

  # ---- stores.pin: known stores only, no duplicates ----
  ((.stores.pin // [])[] | select(. != "messages" and . != "scheduler" and . != "contexts") |
    "stores.pin contains an unknown store: " + .),
  ((.stores.pin // []) as $pin | if ($pin | unique | length) != ($pin | length) then "stores.pin must not contain duplicates" else empty end),

  # ---- roles.*.grants must name a pinned store (or the always-valid "memory") ----
  ((.stores.pin // []) as $pin |
    (.roles // {}) | to_entries[] | . as $r |
    (($r.value.grants // [])[] | . as $g |
      if $g == "memory" then empty
      elif ($pin | index($g)) == null then
        "roles." + $r.key + ".grants names \"" + $g + "\" which is not in stores.pin " + ($pin | tostring)
      else empty end)),

  # ---- stores.memory.mode == per-pane: every dev pane name must be prefixed ----
  (if (.stores.memory.mode // "shared") == "per-pane" then
     ((.project.id // "") as $pid |
       ((.roles // {}) | with_entries(select(.value.env_group == "dev")) | keys) as $dev_roles |
       ((.sessions // [])[] | (.panes // [])[] | . as $p |
         if ($dev_roles | index($p.role)) != null then
           (if ($p.name | startswith($pid + "-") | not) then
              "stores.memory.mode is per-pane: dev pane \"" + $p.name + "\" (role " + $p.role + ") must start with \"" + $pid + "-\""
            else empty end)
         else empty end))
   else empty end),

  # ---- env var NAMES/VALUES ----
  ((.env.groups // {}) | to_entries[] | . as $g |
    (($g.value.values // {}) | to_entries[] | . as $kv | (
      (if ($kv.key | test("\\A[A-Z_][A-Z0-9_]*\\z") | not) then
         "env.groups." + $g.key + ".values key \"" + $kv.key + "\" must match ^[A-Z_][A-Z0-9_]*$"
       else empty end),
      (if (coordination_vars | index($kv.key)) != null then
         "env.groups." + $g.key + ".values must not set " + $kv.key + " -- it is derived from stores.pin, never a free-form env value"
       else empty end),
      (if (harness_engine_vars | index($kv.key)) != null then
         "env.groups." + $g.key + ".values must not set " + $kv.key + " -- it is reserved for engine-owned per-pane harness identity"
       else empty end),
      (($kv.value | if startswith("${PROJECT_ROOT}") then .[("${PROJECT_ROOT}" | length):] else . end) as $rest |
        if ($rest | test("[$`]")) then
          "env.groups." + $g.key + ".values." + $kv.key + " must not contain $ or ` (only an exact \"${PROJECT_ROOT}\" prefix is allowed)"
        else empty end)
    ))),

  # ---- env.pane_name_aliases[] charset -- these become bare env-var NAMES
  #      on the left of "export NAME=..." in adapters.sh's render_env_exports
  #      (the VALUE is printf %q-quoted, the NAME never was); an unrestricted
  #      name lets a config inject a second statement into the export string
  #      that lifecycle.sh later runs via `bash -c` (e.g.
  #      "EVIL; touch /tmp/pwned; export X"). Same charset as
  #      env.groups.*.values keys, for the same reason. ----
  ((.env.pane_name_aliases // [])[] | . as $alias |
    if ($alias | test("\\A[A-Z_][A-Z0-9_]*\\z") | not) then
      "env.pane_name_aliases entry \"" + $alias + "\" must match ^[A-Z_][A-Z0-9_]*$"
    elif (harness_engine_vars | index($alias)) != null then
      "env.pane_name_aliases must not contain reserved engine-owned harness identity name " + $alias
    else empty end),

  # ---- secrets.allow[] charset -- these keys are passed as `adapters.sh
  #      secret-value --key KEY`, which historically resolved them via bash
  #      indirect expansion ("${!key}"). Indirect expansion evaluates an
  #      array-subscript, and a subscript may contain command substitution,
  #      so a key like "x[$(cmd)]" ran `cmd`. adapters.sh no longer uses
  #      indirect expansion at all (printenv instead), but the key is still
  #      charset-restricted here as defense in depth against any future
  #      lookup mechanism that would reintroduce the hazard, and because a
  #      key is inherently meant to be a plain env-var identifier. ----
  secret_validation_errors,

  # ---- behavior.default_start_target must name something startable: it IS
  #      the TARGET a bare `start` uses, so an unresolvable value would only
  #      surface as "unknown session target" at launch time. ----
  ((.behavior.default_start_target // empty) as $t |
    if $t != "all" and (((.sessions // []) | map(.id // "")) | index($t)) == null then
      "behavior.default_start_target must be \"all\" or one of sessions[].id (got: \"" + $t + "\")"
    else empty end),

  # ---- behavior.attach is an enum, not free text: workspace-start.sh
  #      branches on it, so a typo must fail validation rather than silently
  #      fall through to the default. ----
  ((.behavior.attach // empty) as $a |
    if (["if_terminal", "never"] | index($a)) == null then
      "behavior.attach must be one of [\"if_terminal\",\"never\"] (got: \"" + $a + "\")"
    else empty end),

  # ---- permission_mode allowlist (bypassPermissions is never allowed) ----
  ((.roles // {}) | to_entries[] | . as $r | ($r.value.agent.permission_mode // empty) as $pm |
    if (perm_allowed | index($pm)) == null then
      "roles." + $r.key + ".agent.permission_mode must be one of " + (perm_allowed | tostring) + " (got: " + $pm + ")" + (if $pm == "bypassPermissions" then " -- bypassPermissions is never allowed" else "" end)
    else empty end),
  ((.sessions // [])[] | (.panes // [])[] | . as $p | ($p.agent.permission_mode // empty) as $pm |
    if (perm_allowed | index($pm)) == null then
      "pane " + ($p.name // "?") + ".agent.permission_mode must be one of " + (perm_allowed | tostring) + " (got: " + $pm + ")" + (if $pm == "bypassPermissions" then " -- bypassPermissions is never allowed" else "" end)
    else empty end),

  # ---- referential sanity: roles/runtimes/roles must resolve ----
  ((.runtimes // {}) | keys) as $rt_names |
  ((.roles // {}) | to_entries[] | . as $r |
    if ($rt_names | index($r.value.runtime)) == null and $r.value.runtime != "shell" then
      "roles." + $r.key + ".runtime references unknown runtime \"" + ($r.value.runtime // "") + "\" (not declared in runtimes, and not the built-in \"shell\")"
    else empty end),
  (. as $cfg | (.sessions // [])[] | (.panes // [])[] | select(has("runtime")) |
    if (.runtime | type) != "string" then "pane runtime must be a declared runtime name or shell"
    else empty end),
  (. as $cfg | (.sessions // [])[] | (.panes // [])[] | select(has("runtime")) | . as $p |
    if ($p.runtime | type) == "string" and $p.runtime != "shell" and ($rt_names | index($p.runtime)) == null then
      "pane " + $p.name + " references unknown runtime " + $p.runtime
    else empty end),
  ((.roles // {}) | keys) as $role_names |
  ((.sessions // [])[] | (.panes // [])[] | . as $p |
    if ($role_names | index($p.role)) == null then
      "pane " + ($p.name // "?") + " references unknown role \"" + ($p.role // "") + "\""
    else empty end)
]
| flatten
