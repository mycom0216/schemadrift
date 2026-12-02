-- 위험한 변경 모음 (사용: --baseline samples/01_create_schema.sql --large orders)
ALTER TABLE users DROP COLUMN nickname;                       -- SD001
ALTER TABLE users ADD COLUMN phone VARCHAR(20) NOT NULL;      -- SD003
ALTER TABLE orders ALTER COLUMN amount TYPE SMALLINT;         -- SD004 + SD005
ALTER TABLE orders ALTER COLUMN memo TYPE VARCHAR(100);       -- SD004 (축소)
ALTER TABLE orders ALTER COLUMN memo SET NOT NULL;            -- SD008
CREATE INDEX idx_orders_created ON orders (created_at);       -- SD005 (CONCURRENTLY 없음)
