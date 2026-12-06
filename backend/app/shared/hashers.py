from django.contrib.auth.hashers import Argon2PasswordHasher


class TunedArgon2PasswordHasher(Argon2PasswordHasher):
    """Argon2id at the OWASP minimum (19 MiB, t=2, p=1). The library defaults would hurt a 512 MB / 0.1 CPU free instance."""

    time_cost = 2
    memory_cost = 19456
    parallelism = 1
