# One pane-runtime resolver for validation and plan/adapter launch identity.
def pane_runtime(cfg; pane):
  if pane | has("runtime") then pane.runtime else cfg.roles[pane.role].runtime end;

# A compact worker stores a complete choice, including provider defaults.
# The stored agent object replaces both role fields even after a config edit.
def compact_choice(role; pane):
  (pane.agent // role.agent // {}) as $a
  | {runtime: (pane.runtime // role.runtime), model: ($a.model // "inherit"), effort: ($a.effort // "inherit")};

# Accept provider identifiers, never a program, command line, or config fragment.
# The provider decides which model names and effort levels it actually supports.
def valid_choice:
  def token(pattern): type == "string" and . != "null" and test(pattern);
  try (type == "object" and (.runtime == "codex" or .runtime == "claude")
       and (.model | token("\\A[A-Za-z0-9][A-Za-z0-9._:/+@\\[\\]-]*\\z"))
       and (.effort | token("\\A[A-Za-z0-9][A-Za-z0-9_-]*\\z"))) catch false;
