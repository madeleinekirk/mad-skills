# Fixtures

- `skill_invoked.stream.jsonl`: **real** `claude -p --output-format stream-json --verbose --max-turns 1`
  output (Claude Code 2.1.340, 2026-12-09) for the prompt "check my skills" with the skill-check
  skill loaded through a wrapper plugin named `skilltrial`. Trimmed to the events the parser
  reads: init, the assistant `Skill` tool_use, its tool_result and the result. Paths, session
  ids, tool lists and MCP details were removed or replaced.
- `no_skill.stream.jsonl`: **hand-written**, same envelope, with a text-only answer and no
  `Skill` call. Only one live capture was made, so this negative case is synthetic.

Note the real result has `subtype: error_max_turns` and `is_error: true` because of
`--max-turns 1`. That is expected and is not a failed test.
