-- ----------------------------
-- Table structure for task_transaction_log
-- ----------------------------
DROP TABLE IF EXISTS "public"."task_transaction_log";
CREATE TABLE "public"."task_transaction_log" (
    "id" UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    "wsn" VARCHAR(64),
    "task_execution_id" UUID,
    "type" VARCHAR(24),
    "action_key" VARCHAR(24),

    "zindex" INT4,
    "assoc_zindex" INT4,

    "state" VARCHAR(24),
    "contextdata" JSONB NULL DEFAULT NULL,
    "error" JSONB NULL DEFAULT NULL,

    "started_at" TIMESTAMPTZ,
    "ended_at" TIMESTAMPTZ,

    "created_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updated_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "deleted_at" TIMESTAMPTZ,
    "created_by" VARCHAR(36),
    "updated_by" VARCHAR(36),
    "deleted_by" VARCHAR(36)
);
