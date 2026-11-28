"""
NMS Flora - Production Deployment, Pre-Flight, CI, Android & Runbook Tests
"""

import json
import os
import sys
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / 'src'))

from core.preflight import (
    PreflightConfigError,
    REQUIRED_SECRET_VARS,
    validate_preflight_env,
)


class TestDeploymentArtifacts(unittest.TestCase):

    def test_dockerfile_and_render_yaml_hardening(self):
        dockerfile = (ROOT_DIR / "cloud" / "Dockerfile").read_text(encoding='utf-8')
        self.assertIn("FROM python:3.12-slim", dockerfile)
        self.assertIn("USER nmsflora", dockerfile)
        self.assertIn("HEALTHCHECK", dockerfile)
        self.assertIn("/api/health", dockerfile)
        self.assertIn('VOLUME ["/data"]', dockerfile)
        self.assertIn("NMS_FLORA_DB=/data/nms_flora.db", dockerfile)
        self.assertIn("NMS_FLORA_LOCAL_DIR=/data/local_data", dockerfile)
        self.assertIn("NMS_FLORA_ARCHIVE=/data/archive", dockerfile)

        render_yaml = (ROOT_DIR / "cloud" / "render.yaml").read_text(encoding='utf-8')
        self.assertIn("mountPath: /data", render_yaml)
        self.assertIn("NMS_FLORA_PUBLIC_URL", render_yaml)
        self.assertIn("healthCheckPath: /api/health", render_yaml)

        deploy_md = (ROOT_DIR / "DEPLOYMENT.md").read_text(encoding='utf-8')
        self.assertIn("tailscale funnel", deploy_md.lower())
        self.assertIn("cloudflared tunnel route dns", deploy_md.lower())
        self.assertIn("NMS_FLORA_PUBLIC_URL", deploy_md)

    def test_docker_compose_caddy_restic_and_env_example(self):
        compose = (ROOT_DIR / "docker-compose.yml").read_text(encoding='utf-8')
        for token in (
            "nms-flora:",
            "caddy:",
            "restic:",
            "condition: service_healthy",
            "/api/health",
            "RESTIC_PASSWORD",
            "RESTIC_REPOSITORY",
            "NMS_FLORA_PREFLIGHT_STRICT",
            "nms_flora_data:/data",
        ):
            self.assertIn(token, compose)

        caddyfile = (ROOT_DIR / "cloud" / "Caddyfile").read_text(encoding='utf-8')
        self.assertIn("encode zstd gzip", caddyfile)
        self.assertIn("reverse_proxy nms-flora:8080", caddyfile)

        restic_sh = (ROOT_DIR / "cloud" / "restic-backup.sh").read_text(encoding='utf-8')
        self.assertIn("restic backup /data", restic_sh)
        self.assertIn("RESTIC_PASSWORD", restic_sh)

        env_example = (ROOT_DIR / ".env.example").read_text(encoding='utf-8')
        for var in REQUIRED_SECRET_VARS:
            self.assertIn(var, env_example)

    def test_preflight_startup_check_fails_loudly_on_missing_vars(self):
        with self.assertRaises(PreflightConfigError) as ctx:
            validate_preflight_env(env={}, strict=True)
        msg = str(ctx.exception)
        for var in REQUIRED_SECRET_VARS:
            self.assertIn(var, msg)

        valid_env = {
            "NMS_FLORA_WHATSAPP_TOKEN": "EAAG_test",
            "NMS_FLORA_WHATSAPP_PHONE_ID": "1234567890",
            "WHATSAPP_TEMPLATE_NAMES": "bill_cycle_statement,daily_entry_reminder",
            "BACKUP_S3_BUCKET": "nms-backups",
            "BACKUP_S3_ENDPOINT": "https://s3.ap-south-1.amazonaws.com",
            "BACKUP_S3_ACCESS_KEY_ID": "AKIA_TEST",
            "BACKUP_S3_SECRET_ACCESS_KEY": "secret_test",
            "RESTIC_REPOSITORY": "s3:https://s3.ap-south-1.amazonaws.com/nms-backups/restic",
            "RESTIC_PASSWORD": "strong-password",
            "NMS_FLORA_PUBLIC_URL": "https://mandi.example.com",
            "OWNER_WHATSAPP_NUMBER": "+919944271913",
        }
        res = validate_preflight_env(env=valid_env, strict=True)
        self.assertTrue(res["ok"])

    def test_release_workflow_and_runbook(self):
        rel_yml = (ROOT_DIR / ".github" / "workflows" / "release.yml").read_text(encoding='utf-8')
        for token in (
            "- 'v*'",
            "pytest",
            "docker/build-push-action",
            "RENDER_DEPLOY_HOOK_URL",
            "/api/health",
            "/api/server-time",
            "/api/stats",
        ):
            self.assertIn(token, rel_yml)

        runbook = (ROOT_DIR / "RUNBOOK.md").read_text(encoding='utf-8')
        for section in (
            "Daily Flow",
            "15-Day Cycle Flow",
            "Recovery Flow",
            "First 7 Days Go-Live Checklist",
            "journal.jsonl",
            "restic",
        ):
            self.assertIn(section, runbook)

    def test_android_bundle_signing_version_sync_changelog_and_ping_ui(self):
        build_gradle = (ROOT_DIR / "android" / "app" / "build.gradle").read_text(encoding='utf-8')
        self.assertIn("bundle {", build_gradle)
        self.assertIn("enableSplit", build_gradle)
        self.assertIn("signingConfigs", build_gradle)
        self.assertIn("resolveVersionName()", build_gradle)
        self.assertIn("ANDROID_VERSION_NAME", build_gradle)
        self.assertIn("buildConfig true", build_gradle)

        changelog_raw = (ROOT_DIR / "android" / "app" / "src" / "main" / "assets" / "changelog.json").read_text(encoding='utf-8')
        changelog = json.loads(changelog_raw)
        self.assertIsInstance(changelog, list)
        self.assertGreaterEqual(len(changelog), 1)
        self.assertIn("changes", changelog[0])

        main_java = (
            ROOT_DIR / "android" / "app" / "src" / "main" / "java" / "com" / "nmsflora" / "mandi" / "MainActivity.java"
        ).read_text(encoding='utf-8')
        self.assertIn("/api/ping", main_java)
        self.assertIn("Test Connection", main_java)
        self.assertIn("Latency:", main_java)
        self.assertIn("showChangelogIfVersionBumped", main_java)
        self.assertIn("changelog.json", main_java)

        workflow = (ROOT_DIR / ".github" / "workflows" / "android-build.yml").read_text(encoding='utf-8')
        self.assertIn("assembleRelease", workflow)
        self.assertIn("bundleRelease", workflow)
        self.assertIn("ANDROID_KEYSTORE_BASE64", workflow)
        self.assertIn("ANDROID_VERSION_NAME", workflow)


if __name__ == '__main__':
    unittest.main()
