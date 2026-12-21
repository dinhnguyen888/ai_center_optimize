def register(app, registry):
    def include_hint(previous, topic):
        question = previous(topic)
        return question + " Thêm một gợi ý cho mỗi câu hỏi."

    registry.extend("education.revision", include_hint)
