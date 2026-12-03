-- ----------------------------
-- Table structure for apscheduler_jobs
-- ----------------------------
CREATE TABLE IF NOT EXISTS "public"."apscheduler_jobs" (
    "id" VARCHAR(191) PRIMARY KEY,
    "next_run_time" DOUBLE PRECISION,
    "job_state" BYTEA NOT NULL
);
CREATE INDEX IF NOT EXISTS "ix_apscheduler_jobs_next_run_time" ON "public"."apscheduler_jobs" (next_run_time);
