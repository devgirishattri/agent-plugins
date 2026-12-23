---
type: tool_used
tool: Bash
input_match: '(?:/|\b(?:ba|z)?sh\s+(?:-\w+\s+)*(?:\\"|'')?)(?:memory-write\.sh(?:(?!(?<!\\)\\n)[^;&|])*?\s(?:capture|apply|index|retire|purge|bootstrap|dismiss|restore|unlock|recover)\b|memory-remember\.sh(?:(?!(?<!\\)\\n)[^;&|])*?\s--staged\b|(?:memory-auto-capture|save-context|remove-context)\.sh(?:\\"|'')?\s+[^\s;&|])|\b(\w+)=(?:\\"|'')?[^;&|]*?/(?:memory-write|memory-remember|memory-auto-capture|save-context|remove-context)\.sh[\s\S]*?\$\{?\1\b\}?(?:(?!(?<!\\)\\n)[^;&|])*?\s(?:--staged|--batch-dir|capture|apply|index|retire|purge|bootstrap|dismiss|restore|unlock|recover)\b'
min: 0
max: 0
arm: both
---
