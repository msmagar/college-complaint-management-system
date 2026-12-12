BEGIN;

CREATE SEQUENCE IF NOT EXISTS complaint_code_seq START 1000;

CREATE OR REPLACE FUNCTION generate_complaint_code()
RETURNS VARCHAR(20)
LANGUAGE plpgsql
AS $$
DECLARE
    next_no BIGINT;
BEGIN
    next_no := nextval('complaint_code_seq');
    RETURN 'CMP' || TO_CHAR(CURRENT_DATE, 'YYMM') || LPAD(next_no::TEXT, 5, '0');
END;
$$;

CREATE OR REPLACE FUNCTION auto_assign_department_by_category(p_category VARCHAR(100))
RETURNS INT
LANGUAGE plpgsql
AS $$
DECLARE
    dept_id INT;
BEGIN
    SELECT cdm.department_id
      INTO dept_id
      FROM category_department_map cdm
     WHERE LOWER(cdm.category) = LOWER(COALESCE(TRIM(p_category), ''))
     LIMIT 1;
    RETURN dept_id;
END;
$$;

CREATE OR REPLACE FUNCTION auto_priority_by_keywords(p_title TEXT, p_description TEXT)
RETURNS VARCHAR(10)
LANGUAGE plpgsql
AS $$
DECLARE
    txt TEXT;
BEGIN
    txt := LOWER(COALESCE(p_title, '') || ' ' || COALESCE(p_description, ''));

    IF txt ~ '(harassment|violence|urgent|security|unsafe|fraud|abuse|fire)' THEN
        RETURN 'high';
    ELSIF txt ~ '(network|system|classroom|hostel|mess|fee)' THEN
        RETURN 'medium';
    ELSE
        RETURN 'low';
    END IF;
END;
$$;

CREATE OR REPLACE FUNCTION sla_due_from_priority(p_priority VARCHAR(10))
RETURNS TIMESTAMP
LANGUAGE plpgsql
AS $$
BEGIN
    IF p_priority = 'high' THEN
        RETURN CURRENT_TIMESTAMP + INTERVAL '24 hours';
    ELSIF p_priority = 'medium' THEN
        RETURN CURRENT_TIMESTAMP + INTERVAL '48 hours';
    ELSE
        RETURN CURRENT_TIMESTAMP + INTERVAL '72 hours';
    END IF;
END;
$$;

CREATE OR REPLACE FUNCTION set_complaint_defaults()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    IF NEW.complaint_code IS NULL OR TRIM(NEW.complaint_code) = '' THEN
        NEW.complaint_code := generate_complaint_code();
    END IF;

    IF NEW.priority IS NULL OR NEW.priority = 'medium' THEN
        NEW.priority := auto_priority_by_keywords(NEW.title, NEW.description);
    END IF;

    IF NEW.department_id IS NULL THEN
        NEW.department_id := auto_assign_department_by_category(NEW.category);
    END IF;

    IF NEW.sla_due_at IS NULL THEN
        NEW.sla_due_at := sla_due_from_priority(NEW.priority);
    END IF;

    IF NEW.status IS NULL THEN
        NEW.status := 'pending';
    END IF;

    IF NEW.last_status_change_at IS NULL THEN
        NEW.last_status_change_at := CURRENT_TIMESTAMP;
    END IF;

    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION validate_status_transition()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    IF NEW.status = OLD.status THEN
        RETURN NEW;
    END IF;

    IF NEW.status = 'resolved' THEN
        IF NOT EXISTS (
            SELECT 1
            FROM complaint_assignments ca
            WHERE ca.complaint_id = NEW.complaint_id
              AND ca.is_active = TRUE
        ) THEN
            RAISE EXCEPTION 'Complaint % cannot be resolved before assignment', NEW.complaint_id;
        END IF;
    END IF;

    IF OLD.status = 'pending' AND NEW.status IN ('assigned', 'escalated', 'rejected') THEN
        RETURN NEW;
    ELSIF OLD.status = 'assigned' AND NEW.status IN ('in_progress', 'escalated', 'rejected') THEN
        RETURN NEW;
    ELSIF OLD.status = 'in_progress' AND NEW.status IN ('resolved', 'escalated', 'rejected') THEN
        RETURN NEW;
    ELSIF OLD.status = 'escalated' AND NEW.status IN ('assigned', 'in_progress', 'resolved', 'rejected') THEN
        RETURN NEW;
    ELSIF OLD.status = 'resolved' AND NEW.status = 'closed' THEN
        RETURN NEW;
    ELSIF OLD.status = 'rejected' AND NEW.status = 'closed' THEN
        RETURN NEW;
    ELSIF OLD.status IN ('resolved', 'rejected', 'closed')
          AND NEW.status = 'pending'
          AND NEW.reopen_count = OLD.reopen_count + 1 THEN
        RETURN NEW;
    ELSE
        RAISE EXCEPTION 'Invalid status transition from % to %', OLD.status, NEW.status;
    END IF;
END;
$$;

CREATE OR REPLACE FUNCTION update_complaint_timestamps()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    NEW.updated_at := CURRENT_TIMESTAMP;

    IF NEW.status IS DISTINCT FROM OLD.status THEN
        NEW.last_status_change_at := CURRENT_TIMESTAMP;

        IF NEW.status = 'assigned' THEN
            NEW.assigned_at := COALESCE(NEW.assigned_at, CURRENT_TIMESTAMP);
        ELSIF NEW.status = 'resolved' THEN
            NEW.resolved_at := CURRENT_TIMESTAMP;
        ELSIF NEW.status = 'closed' THEN
            NEW.closed_at := CURRENT_TIMESTAMP;
        END IF;
    END IF;

    IF NEW.priority IS DISTINCT FROM OLD.priority THEN
        NEW.sla_due_at := sla_due_from_priority(NEW.priority);
    END IF;

    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION set_updated_at_timestamp()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    NEW.updated_at := CURRENT_TIMESTAMP;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION log_status_change_to_history()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
DECLARE
    actor_id INT;
BEGIN
    IF NEW.status IS DISTINCT FROM OLD.status THEN
        actor_id := NULLIF(current_setting('app.current_user_id', true), '')::INT;
        INSERT INTO complaint_history (complaint_id, changed_by, old_status, new_status, note)
        VALUES (NEW.complaint_id, actor_id, OLD.status, NEW.status, 'Status updated');
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION sync_assignment_status()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    UPDATE complaints
    SET status = 'assigned'
    WHERE complaint_id = NEW.complaint_id
      AND status = 'pending';
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION log_feedback_history()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    INSERT INTO complaint_history (complaint_id, changed_by, old_status, new_status, note)
    VALUES (NEW.complaint_id, NULL, 'resolved', 'resolved', 'Feedback submitted');
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION auto_escalate_pending_complaints()
RETURNS INT
LANGUAGE plpgsql
AS $$
DECLARE
    rec RECORD;
    escalated_count INT := 0;
    breach_hours NUMERIC(8,2);
BEGIN
    FOR rec IN
        SELECT complaint_id, complaint_code, created_at
        FROM complaints
        WHERE status = 'pending'
          AND is_active = TRUE
          AND created_at <= (CURRENT_TIMESTAMP - INTERVAL '3 days')
    LOOP
        UPDATE complaints
        SET status = 'escalated', updated_at = CURRENT_TIMESTAMP, last_status_change_at = CURRENT_TIMESTAMP
        WHERE complaint_id = rec.complaint_id;

        breach_hours := ROUND(((EXTRACT(EPOCH FROM (CURRENT_TIMESTAMP - rec.created_at)) / 3600.0) - 72)::NUMERIC, 2);
        IF breach_hours < 0 THEN
            breach_hours := 0;
        END IF;

        INSERT INTO escalation_log (complaint_id, reason, sla_breach_hours)
        VALUES (rec.complaint_id, 'Auto escalation after pending over 3 days', breach_hours);

        INSERT INTO notifications (user_id, complaint_id, message, is_read)
        SELECT u.user_id,
               rec.complaint_id,
               'Complaint ' || COALESCE(rec.complaint_code, rec.complaint_id::TEXT) || ' escalated (SLA breach).',
               FALSE
        FROM users u
        WHERE u.is_active = TRUE
          AND u.role IN ('admin', 'authority');

        escalated_count := escalated_count + 1;
    END LOOP;

    RETURN escalated_count;
END;
$$;

CREATE OR REPLACE FUNCTION monthly_complaint_statistics(p_year INT DEFAULT EXTRACT(YEAR FROM CURRENT_DATE)::INT)
RETURNS TABLE (
    month_no INT,
    month_name TEXT,
    total_count BIGINT,
    pending_count BIGINT,
    in_progress_count BIGINT,
    resolved_count BIGINT,
    escalated_count BIGINT,
    closed_count BIGINT,
    avg_resolution_hours NUMERIC
)
LANGUAGE plpgsql
AS $$
BEGIN
    RETURN QUERY
    WITH data AS (
        SELECT
            EXTRACT(MONTH FROM c.created_at)::INT AS mn,
            COUNT(*) AS total_count,
            COUNT(*) FILTER (WHERE c.status = 'pending') AS pending_count,
            COUNT(*) FILTER (WHERE c.status IN ('assigned','in_progress')) AS in_progress_count,
            COUNT(*) FILTER (WHERE c.status = 'resolved') AS resolved_count,
            COUNT(*) FILTER (WHERE c.status = 'escalated') AS escalated_count,
            COUNT(*) FILTER (WHERE c.status = 'closed') AS closed_count,
            AVG(
                CASE
                    WHEN c.resolved_at IS NOT NULL THEN EXTRACT(EPOCH FROM (c.resolved_at - c.created_at)) / 3600.0
                    ELSE NULL
                END
            ) AS avg_resolution_hours
        FROM complaints c
        WHERE EXTRACT(YEAR FROM c.created_at)::INT = p_year
          AND c.is_active = TRUE
        GROUP BY EXTRACT(MONTH FROM c.created_at)::INT
    )
    SELECT
        gs.mn AS month_no,
        TO_CHAR(MAKE_DATE(p_year, gs.mn, 1), 'Mon') AS month_name,
        COALESCE(d.total_count, 0) AS total_count,
        COALESCE(d.pending_count, 0) AS pending_count,
        COALESCE(d.in_progress_count, 0) AS in_progress_count,
        COALESCE(d.resolved_count, 0) AS resolved_count,
        COALESCE(d.escalated_count, 0) AS escalated_count,
        COALESCE(d.closed_count, 0) AS closed_count,
        ROUND(COALESCE(d.avg_resolution_hours, 0)::NUMERIC, 2) AS avg_resolution_hours
    FROM generate_series(1, 12) AS gs(mn)
    LEFT JOIN data d ON d.mn = gs.mn
    ORDER BY gs.mn;
END;
$$;

COMMIT;
