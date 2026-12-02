# Architecture

```text
Mattermost -> bot -> local LLM -> RAG or Odoo MCP -> response
```

The LLM only classifies intent, selects tools, and explains results. Odoo is
responsible for calculating metrics; MCP must restrict models, fields,
companies, and read permissions.

The first phase only deploys a company policy chatbot. Odoo write operations
and automatic CMS publishing must go through an approval step.
