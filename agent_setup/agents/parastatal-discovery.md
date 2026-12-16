---
name: parastatal-discovery
title: Parastatal discovery
step: 1
prompt: discover-parastatals
skills: [government-websites]
tools:
  web_search: {max_uses: 8}
  web_fetch: {max_uses: 8, max_content_tokens: 10000}
max_tool_calls: 0
effort: medium
model: claude-sonnet-5-5   # Sonnet 5.5 is the ceiling (also allowed: claude-sonnet-5, claude-haiku-5-5)
---
Finds the parastatal agencies that serve a city: water and sewerage boards, transport
corporations, development authorities and others (metro rail, housing, slum boards…).

It searches the state government portal, the urban development department, the city
government's website and official Acts. Parastatals listed by the research team in the city
register are always included; the agent adds any others it finds, with the evidence.

For each agency it lists, it also finds the agency's own home page in the same step: gov.in,
nic.in and the state portal first, then the open web (only to find the home page). Our own code
opens and rates each home page (no model). A site that is not proved stays "proposed".

**Used in:** Step 1, once per city. **Output:** the list shown on the review screen and in the
Sources workbook's Parastatals sheet.
