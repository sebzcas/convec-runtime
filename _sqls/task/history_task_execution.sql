-- ----------------------------
-- Table structure for task_execution
-- ----------------------------
DROP TABLE IF EXISTS "public"."history_task_execution";
CREATE TABLE "public"."history_task_execution" (
    "id" UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    "task_instance_id" UUID,

    "status" VARCHAR(24),

    "result" JSONB NULL DEFAULT NULL,
    "error" JSONB NULL DEFAULT NULL,

    "started_at" TIMESTAMPTZ,
    "ended_at" TIMESTAMPTZ,
    "canceled_at" TIMESTAMPTZ,

    "interrupt" INT4 DEFAULT 0,
    "progress" INT4 DEFAULT 0,
    "consumer" VARCHAR(100),
    "group" VARCHAR(24),

    "exec_index" INT4 DEFAULT 1,
    "heartbeat_at" TIMESTAMPTZ,
    "lease_expires_at" TIMESTAMPTZ,
    "lease_owner" VARCHAR(128),
    "fencing_token" INT4 DEFAULT 0,

    "dispatch_status" VARCHAR(24),
    "dispatch_detail" JSONB NULL DEFAULT NULL,
    "dispatched_at" TIMESTAMPTZ,
    "dispatching_at" TIMESTAMPTZ,
    "dispatch_token" UUID,

    "fetched_at" TIMESTAMPTZ,

    "created_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updated_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "deleted_at" TIMESTAMPTZ,
    "created_by" VARCHAR(36),
    "updated_by" VARCHAR(36),
    "deleted_by" VARCHAR(36)
);
