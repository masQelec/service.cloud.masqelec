"""Static release gates for optional Kodi maintenance worker creation."""
FLAGS = {
    "legacy_recovery": "RCLONE_LEGACY_RECOVERY_AUTO_ENABLED",
    "normalization": "RCLONE_TWO_MOUNT_NORMALIZATION_AUTO_ENABLED",
    "token_sync": "RCLONE_TOKEN_SYNC_ENABLED",
}


def optional_workers(config):
    return tuple(name for name, flag in FLAGS.items() if getattr(config, flag, False) is True)
