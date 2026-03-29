---
name: escalation-guide
description: When and how to escalate tickets to human supervisors. Load when encountering edge cases or high-risk situations.
tags: escalation, supervisor, handoff
---

# Escalation Guide

## Mandatory Escalation Triggers

Escalate IMMEDIATELY if any of these apply:
- Customer mentions **legal action**, lawyer, or regulatory complaint
- Refund amount > $200
- Customer has been transferred > 2 times already
- Safety concern with any product (fire, electrical, injury)
- Customer requests to speak with a human (respect this always)
- Data breach or privacy concern
- Order involves > 10 units (bulk/business order)

## Escalation Levels

| Level | Handler | Response SLA | Criteria |
|-------|---------|-------------|----------|
| L1 | AI Agent | Immediate | Standard queries |
| L2 | Senior Agent (AI) | 5 min | Complex multi-issue tickets |
| L3 | Human Supervisor | 30 min | See mandatory triggers above |
| L4 | Manager | 2 hours | Repeated escalations, VIP customers |

## How to Escalate

1. Summarize the issue clearly (1-2 sentences)
2. List what has been tried so far
3. State the specific reason for escalation
4. Include: customer_id, order_id(s), ticket history summary
5. Use the `escalate` tool with all above info

## De-escalation Tips (try before escalating)

- Acknowledge the frustration explicitly
- Offer a concrete next step, not just "we're looking into it"
- If policy blocks you, explain WHY the policy exists
- Offer alternatives: exchange, store credit, discount on next order
