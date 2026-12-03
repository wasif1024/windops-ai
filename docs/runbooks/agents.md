# Agent alerts

Runbooks for the alerts the **agents** owner receives: investigation runs, their tools, and what Claude costs. See
[how to use the runbooks](README.md).

The commands under **Check** only read, and `make runbooks-check` runs every one of them on the cluster.

**Stop every agent at once** whenever cost or behaviour is out of hand. Set `WINDOPS_INVESTIGATION_AGENTS=off` in
`.env`, then run `make config`. Investigations go on without agents; people do the work. Set it back to `claude` to
start them again.

## WindopsAgentBudgetExhausted

**Warning.** An agent run reached its token or cost budget and stopped (LLM-010). Its audit record names the run.

**Check**

```sh
make metric QUERY='sum(increase(windops_audit_records_total{action="agent_run.budget_exhausted"}[1d]))'
```

**Fix**

- One run stopping is the budget working. The case stays open and a person carries it on.
- Many runs stopping means the budgets are too small for the work, or runs loop. A loop shows as the same tool called
  again and again in the run's trace, in LangSmith. See [WindopsAgentToolFailing](#windopsagenttoolfailing).
- Budgets, models and prices are in the Claude policy, `shared/claude/src/windops_claude/claude-policy.yaml`. A
  change to it is reviewed like code, and `make claude-policy-lock` records its new hash (LLM-001).

**Confirm:** later runs finish within their budgets.

## WindopsAgentRunsPausedClaudeDown

**Warning.** Claude cannot be reached, so agent runs paused instead of failing. They keep their checkpoints
([ADR 0046](../adr/0046-claude-down-pauses-runs-and-they-resume-themselves.md)).

**Check**

```sh
make metric QUERY='sum(increase(windops_agent_runs_paused_claude_down_total[1h]))'
make metric QUERY='max by (dependency) (windops_circuit_breaker_state{workload="windops-agent-runtime"})'
```

**Fix**

- Anthropic's status page says whether Claude is down for everyone. If it is, wait: every 30 seconds an idle worker
  checks Claude's breaker, and once it closes, every run paused for Claude is queued again by itself.
- If only WindOps cannot reach it, look at the Agent Runtime's log for the error,
  `make logs NAME=windops-agent-runtime`. A refused key (401) is not Claude being down, and fails the run instead.
  The key is `ANTHROPIC_API_KEY`, which `make secrets` puts in the cluster.
- A run a person paused is never resumed this way; they resume it themselves.

**Confirm:** the breaker's state is 0, and paused runs are running again.

## WindopsAgentTracesDropped

**Warning.** Agent traces could not be sent to LangSmith and were dropped. The audit trail is complete, and remains
the record (SRS 7.7).

**Check**

```sh
make metric QUERY='sum(increase(windops_agent_traces_dropped_total[1h]))'
```

**Fix**

- LangSmith down: its status page says so. Traces sent meanwhile are lost to LangSmith only; nothing waits for them.
- LangSmith refusing: `LANGSMITH_API_KEY` is wrong or expired. Renew it in `.env`, then `make secrets` and restart
  the Agent Runtime: `kubectl --context windops rollout restart deploy/windops-agent-runtime --namespace windops-application`.
- `make trace-check` proves traces reach LangSmith, redacted.

**Confirm:** the count stops rising.

## WindopsAgentToolFailing

**Warning.** An agent's calls to one tool have failed 5 times or more for 10 minutes: the MCP server is down or
refusing, or the agent is calling it wrongly.

**Check**

```sh
make metric QUERY='sum by (agent, server, tool, outcome) (increase(windops_agent_tool_calls_total{outcome!="ok"}[1h])) > 0'
kubectl --context windops get pods --namespace windops-mcp
```

**Fix**

- A server that is down: see its pod and logs, `make logs NAME=windops-mcp-<server>`.
- `failed` means no answer came: the server is down or too slow. `error` is the server's own answer, refusals
  included.
- A refusal is often the agent asking for something its allowlist or its delegation does not give it. That is the
  boundary working ([ADR 0019](../adr/0019-agent-identities-delegations-and-agent-tokens.md)); if the agent needs
  the tool, change its allowlist by pull request.
- A tenant that turned off an egress path refuses its tools on purpose ([ADR 0048](../adr/0048-each-tenant-turns-off-its-egress-paths.md)).
- An agent that keeps misusing a tool needs a regression scenario that catches it, then a prompt fix:
  `make regression` scores it at no cost.

**Confirm:** the failures stop rising.

## WindopsModelCostHigh

**Warning.** Claude cost more than $20 in the last hour, across every run: far beyond a few investigations.

**Check**

```sh
make metric QUERY='sum(increase(windops_llm_cost_usd_total[1h]))'
make metric QUERY='topk(5, sum by (role, model) (increase(windops_llm_cost_usd_total[1h])))'
```

**Fix**

- Stop the agents first, as above, if the cost is still climbing. Every run is already bounded by its own budget, so
  this is many runs, not one.
- Many cases opened at once, such as a fleet-wide fault, each start a run. That is real work; decide whether it is
  worth it, case by case.
- One role far above the rest is likely an agent looping: see [WindopsAgentToolFailing](#windopsagenttoolfailing).
- Set a spending limit in the Anthropic console too, which holds even if the platform does not.

**Confirm:** the hourly cost falls below $20.
