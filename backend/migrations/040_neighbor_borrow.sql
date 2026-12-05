-- 邻栏借阅授权：只有处于有效期且未撤销的授权才能被试算作业引用
CREATE TABLE board_access_grants (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    holder_board text NOT NULL REFERENCES street_boards(code),
    donor_board text NOT NULL REFERENCES street_boards(code),
    granted_at timestamptz NOT NULL DEFAULT now(),
    valid_from timestamptz NOT NULL DEFAULT now(),
    valid_until timestamptz NOT NULL,
    revoked_at timestamptz,
    granted_by text NOT NULL REFERENCES users(username),
    CHECK (holder_board <> donor_board),
    CHECK (valid_until > valid_from),
    CHECK (revoked_at IS NULL OR revoked_at >= valid_from)
);
CREATE INDEX board_grants_holder ON board_access_grants(holder_board) WHERE revoked_at IS NULL;

-- 每次试算固定一份授权与训练快照；撤权后旧作业不得再放出借样估值
CREATE TABLE forecast_borrow_snapshots (
    job_id bigint PRIMARY KEY REFERENCES jobs(id),
    plan text NOT NULL REFERENCES placement_plans(code),
    holder_board text NOT NULL REFERENCES street_boards(code),
    donor_boards jsonb NOT NULL,
    grant_ids jsonb NOT NULL,
    training_sha256 text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- 本栏留作核对的观测档：排除训练，只用于预测误差评估
ALTER TABLE flip_histories ADD COLUMN evaluation_holdout boolean NOT NULL DEFAULT false;
CREATE INDEX flip_histories_board_holdout ON flip_histories(board, evaluation_holdout);
