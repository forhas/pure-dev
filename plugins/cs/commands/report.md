---
description: Record something cs did wrong, for the next feedback harvest
argument-hint: <what went wrong>
disable-model-invocation: true
---
The `cs` hook records the report before this text reaches you. If you read this, the hook did not
run. Tell the user:

- The `cs` plugin needs Python 3.10 or later as `python3`, `python` or `py -3`. Without one its
  hooks do nothing.
- From a terminal, `cs report "<what went wrong>"` records it too.
