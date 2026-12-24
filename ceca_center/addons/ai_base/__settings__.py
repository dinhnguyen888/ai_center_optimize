{'fields': {'provider_url': {'type': 'str', 'default': '', 'url': 'origin'},
            'provider_model': {'type': 'str', 'default': ''},
            'provider_api_key': {'type': 'str', 'default': '', 'secret': True},
            'tool_timeout_seconds': {'type': 'int', 'default': 10, 'min': 1, 'max': 120},
            'provider_output_tokens': {'type': 'int', 'default': 4096, 'min': 1}}}
