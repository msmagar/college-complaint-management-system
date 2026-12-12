BEGIN;

CREATE EXTENSION IF NOT EXISTS pgcrypto;

INSERT INTO departments (department_name, email)
VALUES
    ('Administration', 'admin@college.edu'),
    ('IT Services', 'it@college.edu'),
    ('Academics', 'academics@college.edu'),
    ('Hostel', 'hostel@college.edu'),
    ('Facilities', 'facilities@college.edu')
ON CONFLICT (department_name) DO NOTHING;

INSERT INTO category_department_map (category, department_id)
SELECT v.category, d.department_id
FROM (
    VALUES
      ('network', 'IT Services'),
      ('software', 'IT Services'),
      ('hostel', 'Hostel'),
      ('mess', 'Hostel'),
      ('curriculum', 'Academics'),
      ('faculty', 'Academics'),
      ('classroom', 'Facilities'),
      ('electricity', 'Facilities'),
      ('fees', 'Administration'),
      ('security', 'Administration')
) AS v(category, dept_name)
JOIN departments d ON d.department_name = v.dept_name
ON CONFLICT (category) DO UPDATE SET department_id = EXCLUDED.department_id;

INSERT INTO users (name, email, password_hash, role, department_id, is_active)
SELECT
    u.name,
    u.email,
    crypt(u.plain_password, gen_salt('bf')),
    u.role,
    d.department_id,
    TRUE
FROM (
    VALUES
      ('System Admin', 'admin@college.edu', 'Password@123', 'admin', 'Administration'),
      ('Dean Authority', 'authority@college.edu', 'Password@123', 'authority', 'Academics'),
      ('IT Staff', 'staff1@college.edu', 'Password@123', 'staff', 'IT Services'),
      ('Hostel Staff', 'staff2@college.edu', 'Password@123', 'staff', 'Hostel'),
      ('Alice Student', 'student1@college.edu', 'Password@123', 'student', 'Academics'),
      ('Bob Faculty', 'faculty1@college.edu', 'Password@123', 'faculty', 'Academics'),
      ('Carol Student', 'student2@college.edu', 'Password@123', 'student', 'Hostel')
) AS u(name, email, plain_password, role, dept_name)
LEFT JOIN departments d ON d.department_name = u.dept_name
ON CONFLICT (email) DO NOTHING;

WITH refs AS (
    SELECT
      (SELECT user_id FROM users WHERE email = 'student1@college.edu') AS student_id,
      (SELECT user_id FROM users WHERE email = 'faculty1@college.edu') AS faculty_id,
      (SELECT user_id FROM users WHERE email = 'student2@college.edu') AS student2_id,
      (SELECT user_id FROM users WHERE email = 'staff1@college.edu') AS staff1_id,
      (SELECT user_id FROM users WHERE email = 'staff2@college.edu') AS staff2_id,
      (SELECT user_id FROM users WHERE email = 'admin@college.edu') AS admin_id,
      (SELECT department_id FROM departments WHERE department_name = 'IT Services') AS it_dept,
      (SELECT department_id FROM departments WHERE department_name = 'Hostel') AS hostel_dept,
      (SELECT department_id FROM departments WHERE department_name = 'Facilities') AS fac_dept
)
INSERT INTO complaints (
    title, description, category, priority, status,
    student_id, department_id, created_at, sla_due_at, is_active, is_draft
)
SELECT
    c.title,
    c.description,
    c.category,
    c.priority,
    c.status,
    c.student_id,
    c.department_id,
    c.created_at,
    c.sla_due_at,
    TRUE,
    FALSE
FROM (
    SELECT
      'Campus Wi-Fi unstable'::TEXT AS title,
      'Internet disconnects repeatedly in library and block-A.'::TEXT AS description,
      'network'::TEXT AS category,
      'high'::TEXT AS priority,
      'assigned'::TEXT AS status,
      refs.student_id AS student_id,
      refs.it_dept AS department_id,
      CURRENT_TIMESTAMP - INTERVAL '2 days' AS created_at,
      CURRENT_TIMESTAMP - INTERVAL '1 day' AS sla_due_at
    FROM refs
    UNION ALL
    SELECT
      'Hostel water leakage',
      'Leakage in Hostel B bathroom causing unsafe floor conditions.',
      'hostel',
      'medium',
      'in_progress',
      refs.student2_id,
      refs.hostel_dept,
      CURRENT_TIMESTAMP - INTERVAL '1 day',
      CURRENT_TIMESTAMP + INTERVAL '1 day'
    FROM refs
    UNION ALL
    SELECT
      'Projector failure in Room 204',
      'Projector has no display and classes are impacted.',
      'classroom',
      'medium',
      'pending',
      refs.faculty_id,
      refs.fac_dept,
      CURRENT_TIMESTAMP - INTERVAL '12 hours',
      CURRENT_TIMESTAMP + INTERVAL '2 days'
    FROM refs
) c
WHERE c.student_id IS NOT NULL
  AND NOT EXISTS (
      SELECT 1 FROM complaints x WHERE x.title = c.title
  );

WITH c1 AS (
    SELECT complaint_id FROM complaints WHERE title = 'Campus Wi-Fi unstable' ORDER BY complaint_id DESC LIMIT 1
),
c2 AS (
    SELECT complaint_id FROM complaints WHERE title = 'Hostel water leakage' ORDER BY complaint_id DESC LIMIT 1
),
s1 AS (
    SELECT user_id FROM users WHERE email = 'staff1@college.edu' LIMIT 1
),
s2 AS (
    SELECT user_id FROM users WHERE email = 'staff2@college.edu' LIMIT 1
),
a AS (
    SELECT user_id FROM users WHERE email = 'admin@college.edu' LIMIT 1
)
INSERT INTO complaint_assignments (complaint_id, staff_id, assigned_by, response, status, is_active)
SELECT c1.complaint_id, s1.user_id, a.user_id, 'Initial network diagnostics started.', 'assigned', TRUE
FROM c1, s1, a
WHERE c1.complaint_id IS NOT NULL
  AND NOT EXISTS (
      SELECT 1
      FROM complaint_assignments ca
      WHERE ca.complaint_id = c1.complaint_id
  )
UNION ALL
SELECT c2.complaint_id, s2.user_id, a.user_id, 'Maintenance ticket raised.', 'in_progress', TRUE
FROM c2, s2, a
WHERE c2.complaint_id IS NOT NULL
  AND NOT EXISTS (
      SELECT 1
      FROM complaint_assignments ca
      WHERE ca.complaint_id = c2.complaint_id
  );

WITH ch AS (
    SELECT complaint_id, status FROM complaints
)
INSERT INTO complaint_history (complaint_id, changed_by, old_status, new_status, note)
SELECT
    ch.complaint_id,
    NULL,
    NULL,
    'pending',
    'Complaint submitted'
FROM ch
WHERE NOT EXISTS (
    SELECT 1 FROM complaint_history h WHERE h.complaint_id = ch.complaint_id
);

WITH u AS (
    SELECT user_id FROM users WHERE email = 'student1@college.edu' LIMIT 1
),
c AS (
    SELECT complaint_id FROM complaints WHERE title = 'Campus Wi-Fi unstable' ORDER BY complaint_id DESC LIMIT 1
)
INSERT INTO notifications (user_id, complaint_id, message, is_read)
SELECT
    u.user_id,
    c.complaint_id,
    'Your complaint has been assigned to IT staff.',
    FALSE
FROM u, c
WHERE u.user_id IS NOT NULL
  AND c.complaint_id IS NOT NULL
  AND NOT EXISTS (
      SELECT 1 FROM notifications n
      WHERE n.user_id = u.user_id
        AND n.complaint_id = c.complaint_id
        AND n.message = 'Your complaint has been assigned to IT staff.'
  );

COMMIT;
