from ceca_center.orm import Field, Model


class GradedTopic(Model):
    _inherit = "study.topic"
    grade = Field(int)

    def prompt_title(self, topic_id):
        title = super().prompt_title(topic_id)
        grade = self.records.read(topic_id)["grade"]
        return title if grade is None else f"{title} (lớp {grade})"


def register(app, registry):
    registry.model(GradedTopic)
