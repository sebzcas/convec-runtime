-- ----------------------------
-- Table structure for asset_server
-- ----------------------------
DROP TABLE IF EXISTS "public"."asset_server";
CREATE TABLE "public"."asset_server" (
    "id" UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    "platform_name" VARCHAR(36),
    "platform_type" VARCHAR(24),

    "global_id" VARCHAR(512),
    "asset_type" VARCHAR(24),

    "native_id" VARCHAR(64),
    "hostname" VARCHAR(36),
    "private_ips" VARCHAR(39)[] NOT NULL DEFAULT ARRAY[]::VARCHAR(39)[],
    "public_ips" VARCHAR(39)[] NOT NULL DEFAULT ARRAY[]::VARCHAR(39)[],

    "name" VARCHAR(36),
    "owner" VARCHAR(36),
    "biz_status" VARCHAR(24),
    "landscape" VARCHAR(24),
    "priority" VARCHAR(24),

    "tags" VARCHAR(36)[] NOT NULL DEFAULT ARRAY[]::VARCHAR(36)[],
    "extra" JSONB NULL DEFAULT NULL,

    "created_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updated_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "deleted_at" TIMESTAMPTZ,
    "created_by" VARCHAR(36),
    "updated_by" VARCHAR(36),
    "deleted_by" VARCHAR(36)
);