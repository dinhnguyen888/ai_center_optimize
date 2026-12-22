{'fields': {'chat_requests_per_minute': {'type': 'int', 'default': 10, 'min': 1},
            'conversation_days': {'type': 'int', 'default': 30, 'min': 1, 'max': 365},
            'chat_concurrency': {'type': 'int', 'default': 2, 'min': 1, 'max': 16},
            'chat_context_bytes': {'type': 'int', 'default': 48000, 'min': 4096, 'max': 60000}}}
