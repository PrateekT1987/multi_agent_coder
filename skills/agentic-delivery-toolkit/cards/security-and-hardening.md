Treat every input as untrusted:
- Validate at the boundary (types, lengths, ranges, allowlists) and use the
  parsed value downstream.
- Never build SQL, shell or HTML from strings: parameterize queries, pass
  argv lists, rely on framework escaping.
- No eval/exec, os.system, shell=True, pickle/marshal on untrusted data, or
  yaml.load without SafeLoader.
- Secrets come from the environment; never hardcode keys, passwords or
  tokens, and never commit .env.
- Error bodies stay generic; details go to logs. Never disable TLS
  verification.
- Resolve and confine any user-named file path to an allowed root.
