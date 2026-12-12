BEGIN;

DROP TRIGGER IF EXISTS trg_complaint_defaults_before_insert ON complaints;
CREATE TRIGGER trg_complaint_defaults_before_insert
BEFORE INSERT ON complaints
FOR EACH ROW
EXECUTE FUNCTION set_complaint_defaults();

DROP TRIGGER IF EXISTS trg_complaint_validate_transition_before_update ON complaints;
CREATE TRIGGER trg_complaint_validate_transition_before_update
BEFORE UPDATE OF status ON complaints
FOR EACH ROW
WHEN (OLD.status IS DISTINCT FROM NEW.status)
EXECUTE FUNCTION validate_status_transition();

DROP TRIGGER IF EXISTS trg_complaint_timestamps_before_update ON complaints;
CREATE TRIGGER trg_complaint_timestamps_before_update
BEFORE UPDATE ON complaints
FOR EACH ROW
EXECUTE FUNCTION update_complaint_timestamps();

DROP TRIGGER IF EXISTS trg_complaint_history_after_status_update ON complaints;
CREATE TRIGGER trg_complaint_history_after_status_update
AFTER UPDATE OF status ON complaints
FOR EACH ROW
WHEN (OLD.status IS DISTINCT FROM NEW.status)
EXECUTE FUNCTION log_status_change_to_history();

DROP TRIGGER IF EXISTS trg_assignment_sync_status_after_insert ON complaint_assignments;
CREATE TRIGGER trg_assignment_sync_status_after_insert
AFTER INSERT ON complaint_assignments
FOR EACH ROW
EXECUTE FUNCTION sync_assignment_status();

DROP TRIGGER IF EXISTS trg_assignment_updated_at_before_update ON complaint_assignments;
CREATE TRIGGER trg_assignment_updated_at_before_update
BEFORE UPDATE ON complaint_assignments
FOR EACH ROW
EXECUTE FUNCTION set_updated_at_timestamp();

DROP TRIGGER IF EXISTS trg_feedback_history_after_insert ON feedback;
CREATE TRIGGER trg_feedback_history_after_insert
AFTER INSERT ON feedback
FOR EACH ROW
EXECUTE FUNCTION log_feedback_history();

COMMIT;
