from celery import shared_task

from .models import MessageStatus, StudioMessage


@shared_task(
    name="studio.generate_options",
    ignore_result=True,
    acks_late=True,
    soft_time_limit=280,
    time_limit=300,
)
def generate_options(*, message_id: str) -> str:
    from .services import run_generation

    message = StudioMessage.objects.select_related("project__tenant").filter(pk=message_id).first()
    if message is None or message.status != MessageStatus.PENDING:
        return "skipped"
    try:
        run_generation(message)
    except Exception:
        StudioMessage.objects.filter(pk=message_id).update(
            status=MessageStatus.FAILED,
            error="Something went wrong while designing. Please try again.",
        )
        raise
    return "done"
