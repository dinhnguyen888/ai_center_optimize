from .client import Collection


def register(app, registry):
    def collection(namespace, dimensions, fingerprint):
        return Collection(app.state.settings, namespace, dimensions, fingerprint)

    registry.provide("vector_qdrant.collection", collection)
