---
description: Close this topic in cs
disable-model-invocation: true
---
The `cs` hook closes the topic before this text reaches you. If you read this, the hook did not
run. Tell the user:

- The `cs` plugin needs Python 3.10 or later as `python3`, `python` or `py -3`. Without one its
  hooks do nothing. With one, `/cs:done` closes the topic.
- From a terminal, `cs done <n>` closes it too. If there is no `cs` command, run `/cs:setup` to
  create it.
