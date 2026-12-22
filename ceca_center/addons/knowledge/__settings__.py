{'fields': {'knowledge_document_limit': {'type': 'int', 'default': 1000, 'min': 1},
            'knowledge_page_limit': {'type': 'int', 'default': 10000, 'min': 1},
            'max_upload_bytes': {'type': 'int', 'default': 10000000, 'min': 1, 'max': 10000000},
            'max_pages': {'type': 'int', 'default': 5, 'min': 1, 'max': 5},
            'retrieval_mode': {'type': 'str', 'default': 'qdrant'},
            'vector_fallback': {'type': 'bool', 'default': True}}}
