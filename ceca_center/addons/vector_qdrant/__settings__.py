{'fields': {
    'qdrant_api_key': {'type': 'str', 'default': '', 'secret': True},
    'qdrant_url': {'type': 'str', 'default': '', 'url': 'service'},
    'qdrant_collection': {'type': 'str', 'default': 'ai_documents'},
    'vector_timeout_seconds': {'type': 'int', 'default': 5, 'min': 1, 'max': 60},
}}
