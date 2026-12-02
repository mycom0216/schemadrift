/* 외래키 인덱스 누락, 이름 변경, 테이블 삭제 */
CREATE TABLE comments (
    id BIGSERIAL PRIMARY KEY,
    order_id BIGINT NOT NULL,
    body TEXT,
    FOREIGN KEY (order_id) REFERENCES orders (id)             -- SD006
);

ALTER TABLE orders RENAME COLUMN memo TO note;                -- SD007
ALTER TABLE orders RENAME TO purchases;                       -- SD007
DROP INDEX idx_orders_user_id;                                -- SD009
DROP TABLE legacy_audit;                                      -- SD002
