-- The whole pipeline: one materialized view with five invented rows.
-- The definition has no tags, because a pipeline table cannot declare them.

CREATE OR REFRESH MATERIALIZED VIEW employee AS
SELECT * FROM VALUES
  (1, 'Anna Jansen',   DATE '1985-03-14', 'Finance',    5200, 'anna@example.com'),
  (2, 'Bram de Vries', DATE '1990-07-02', 'Operations', 4100, 'bram@example.com'),
  (3, 'Clara Visser',  DATE '1978-11-23', 'HR',         4800, 'clara@example.com'),
  (4, 'Daan Bakker',   DATE '1995-01-30', 'IT',         5600, 'daan@example.com'),
  (5, 'Eva Smit',      DATE '1988-09-09', 'Operations', 3900, 'eva@example.com')
AS t(employee_id, full_name, birth_date, department, salary, email);
