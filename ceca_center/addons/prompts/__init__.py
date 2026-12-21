def register(app, registry):
    registry.provide("prompts.render", lambda template, **values: template.format(**values))
