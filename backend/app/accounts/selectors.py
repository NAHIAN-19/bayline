from app.shared.exceptions import Unauthenticated

from .models import User


def user_get(user_id: int) -> User:
    user = User.objects.filter(pk=user_id, is_active=True).only("id", "email", "role").first()
    if user is None:
        raise Unauthenticated("Account not found or disabled.")
    return user
