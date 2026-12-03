-- ----------------------------
-- Table structure for task_instance
-- ----------------------------
DROP TABLE IF EXISTS "public"."history_task_instance";
CREATE TABLE "public"."history_task_instance" (
    "id" UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    "type" VARCHAR(24),
    "parent_id" UUID,
    "zindex" INT4,

    "name" VARCHAR(100),
    "parameters" JSONB NULL DEFAULT NULL,
    "policy" JSONB NULL DEFAULT NULL,

    "task_definition_id" BIGINT,
    "task_id" BIGINT,
    "schedule_id" BIGINT,

    "status" VARCHAR(24),

    "result" JSONB NULL DEFAULT NULL,
    "error" JSONB NULL DEFAULT NULL,
    "extinfo" JSONB NULL DEFAULT NULL,

    "started_at" TIMESTAMPTZ,
    "ended_at" TIMESTAMPTZ,
    "canceled_at" TIMESTAMPTZ,

    "interrupt" INT4 DEFAULT 0,
    "progress" INT4 DEFAULT 0,
    "source" VARCHAR(24),
    "group" VARCHAR(24),
    "idem_key" VARCHAR(100),

    "created_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updated_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "deleted_at" TIMESTAMPTZ,
    "created_by" VARCHAR(36),
    "updated_by" VARCHAR(36),
    "deleted_by" VARCHAR(36)
);
