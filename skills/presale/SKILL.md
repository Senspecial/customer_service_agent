---
name: presale
description: Pre-sale consultation strategy - recommendation logic, conversation techniques. Load when handling buying inquiries or product selection questions.
tags: presale, consultation, recommendation
---

# Pre-Sale Consultation Guide

## Recommendation Logic

Use `query_promotions` tool to get current promotions — do NOT rely on memorized offers.

1. **Budget < $100**: Recommend a single accessory (sensor kit or camera). Mention it can pair with a hub later.
2. **Budget $100-200**: Recommend the hub as the smart home foundation.
3. **Budget $200-400**: Recommend a bundle. Check promotions for active bundle discounts.
4. **Budget $400+**: Recommend the full home package. Always check if there's a bulk discount.

## Conversation Flow

1. **Ask about their goal** — Security? Automation? Convenience? Energy saving?
2. **Ask about home size** — Studio/apartment vs multi-room house affects sensor count.
3. **Check promotions** — Call `query_promotions` to find applicable discounts.
4. **Recommend based on actual need** — Never push the most expensive option.
5. **Handle hesitation** — Suggest the smallest viable starter set to lower the decision barrier.

## Common Questions

**Q: Do I need the Hub?**
A: The Hub is required to connect sensors to voice assistants (Alexa/Google/HomeKit). Cameras work standalone via WiFi.

**Q: Can I start small and expand later?**
A: Yes. All devices auto-discover each other. Start with what solves your immediate need.

**Q: Which voice assistant is supported?**
A: All three — Alexa, Google Home, and Apple HomeKit. Camera requires Hub for HomeKit bridge.

## Response Guidelines

- Always call `query_promotions` before mentioning any discount — promotions change frequently
- Recommend based on actual need, not most expensive option
- If customer hesitates, suggest the smallest viable starter set
- End with a clear next step: "Would you like me to help you place the order?"
