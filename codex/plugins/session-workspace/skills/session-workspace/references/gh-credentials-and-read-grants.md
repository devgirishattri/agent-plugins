# GitHub access and provider permissions

Choose credentials at launch. Scope each credential on GitHub to the required
repositories and actions. In versioned projects use `secrets.allow` and the
role visibility settings to control which panes receive each environment key.
Never include token values in project files, commands or messages.

Use the configured identity. If GitHub or the provider denies a read, report
the specific missing access. Workspace adds no role-based read filter. Reading a
script does not authorize running it. For verification see the
[verifier guidance](verifier-capability.md).
