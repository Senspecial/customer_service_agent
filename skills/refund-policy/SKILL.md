---
name: refund-policy
description: Company refund and return policies. Load when handling refund requests, return inquiries, or compensation disputes.
tags: refund, return, compensation
---

# Refund & Return Policy

## Refund Eligibility

| Condition | Window | Refund Type |
|-----------|--------|-------------|
| Unopened, original packaging | 30 days | Full refund |
| Opened, defective | 30 days | Full refund |
| Opened, not defective | 15 days | Refund minus 15% restocking fee |
| Digital product, not downloaded | 7 days | Full refund |
| Digital product, downloaded | Not eligible | No refund |

## Auto-Approve Thresholds

- Order total <= $50 AND customer account age > 6 months: **auto-approve**
- Order total <= $20: **auto-approve regardless**
- Order total > $200: **requires supervisor approval** (use escalate tool)

## Refund Processing

1. Verify order exists and is within refund window
2. Check customer history for abuse patterns (>3 refunds in 90 days = flag)
3. If auto-approve eligible: process immediately, notify customer
4. If not: escalate with reason and order details

## Compensation Guidelines

- Late delivery (>3 days): offer 10% discount coupon
- Wrong item shipped: full refund + free return shipping + 15% coupon
- Damaged in transit: full refund or replacement, customer's choice

## Response Templates

When approving: "We've processed your refund of ${amount} for order #{order_id}. Please allow 5-7 business days for the amount to appear in your account."

When denying: "Unfortunately, order #{order_id} is outside our {N}-day return window. We'd be happy to help with an exchange or store credit instead."
