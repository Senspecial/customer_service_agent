---
name: product-knowledge
description: Product catalog, specs, troubleshooting guides. Load when handling technical support or product questions.
tags: product, tech-support, troubleshooting
---

# Product Knowledge Base

## Product Catalog

### SmartHome Hub Pro (SKU: SH-100)
- Price: $149.99
- Connectivity: WiFi 6, Bluetooth 5.2, Zigbee 3.0, Thread
- Known issues: firmware v2.1.3 causes intermittent Zigbee drops → update to v2.1.5
- Troubleshooting: factory reset = hold button 10s until LED flashes red 3x

### SmartHome Camera (SKU: SH-200)
- Price: $79.99
- Resolution: 2K, night vision, two-way audio
- Known issues: iOS app v3.0.1 shows "device offline" falsely → force quit and reopen
- Troubleshooting: if no video feed, check that port 8554 is not blocked by router

### SmartHome Sensor Kit (SKU: SH-300)
- Price: $49.99
- Includes: 2x door/window, 1x motion, 1x temp/humidity
- Battery: CR2032, ~12 months life
- Troubleshooting: if sensor not pairing, remove battery for 30s, re-pair within 3min

## Common Troubleshooting Steps

1. **Device won't connect**: Check WiFi is 2.4GHz (not 5GHz). Reboot router. Try again.
2. **App crashes**: Clear cache, reinstall. If persists, check device compatibility list.
3. **Automation not triggering**: Verify all devices in same "Home". Check automation conditions.

## Compatibility Matrix

| Device | iOS 15+ | Android 12+ | Alexa | Google Home | HomeKit |
|--------|---------|-------------|-------|-------------|---------|
| SH-100 | Yes | Yes | Yes | Yes | Yes |
| SH-200 | Yes | Yes | Yes | Yes | No |
| SH-300 | Yes | Yes | Via Hub | Via Hub | Via Hub |
