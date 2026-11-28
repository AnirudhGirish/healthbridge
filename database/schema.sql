-- HealthBridge PostgreSQL schema - generated from the Alembic migrations
-- (flask --app run db upgrade --sql). The supported way to create/upgrade the database
-- is `flask --app run db upgrade`; this file is for a manual setup (e.g. the Supabase SQL
-- editor) and ends stamped at the migration head so Alembic continues from there.
-- It also enables Row Level Security on every table and revokes the Supabase Data API
-- roles (anon, authenticated), so the public REST API can never read medical data.
--   psql "$DATABASE_URL" -f database/schema.sql
BEGIN;

CREATE TABLE alembic_version (
    version_num VARCHAR(32) NOT NULL, 
    CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
);

-- Running upgrade  -> 9f30742aa06a

CREATE TABLE diseases (
    id SERIAL NOT NULL, 
    name VARCHAR(200) NOT NULL, 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    PRIMARY KEY (id)
);

CREATE INDEX ix_diseases_created_at ON diseases (created_at);

CREATE UNIQUE INDEX ix_diseases_name ON diseases (name);

CREATE TABLE medical_references (
    id SERIAL NOT NULL, 
    term VARCHAR(200) NOT NULL, 
    payload JSON NOT NULL, 
    sources JSON NOT NULL, 
    fetched_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    PRIMARY KEY (id)
);

CREATE INDEX ix_medical_references_created_at ON medical_references (created_at);

CREATE UNIQUE INDEX ix_medical_references_term ON medical_references (term);

CREATE TABLE specializations (
    id SERIAL NOT NULL, 
    name VARCHAR(100) NOT NULL, 
    description VARCHAR(300), 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    UNIQUE (name)
);

CREATE INDEX ix_specializations_created_at ON specializations (created_at);

CREATE TABLE symptoms (
    id SERIAL NOT NULL, 
    name VARCHAR(160) NOT NULL, 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    PRIMARY KEY (id)
);

CREATE INDEX ix_symptoms_created_at ON symptoms (created_at);

CREATE UNIQUE INDEX ix_symptoms_name ON symptoms (name);

CREATE TABLE users (
    id SERIAL NOT NULL, 
    full_name VARCHAR(120) NOT NULL, 
    email VARCHAR(190) NOT NULL, 
    phone VARCHAR(20) NOT NULL, 
    date_of_birth DATE, 
    password_hash VARCHAR(255) NOT NULL, 
    role VARCHAR(20) NOT NULL, 
    is_active BOOLEAN NOT NULL, 
    last_login_at TIMESTAMP WITHOUT TIME ZONE, 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    PRIMARY KEY (id)
);

CREATE INDEX ix_users_created_at ON users (created_at);

CREATE UNIQUE INDEX ix_users_email ON users (email);

CREATE INDEX ix_users_role ON users (role);

CREATE TABLE audit_logs (
    id SERIAL NOT NULL, 
    user_id INTEGER, 
    action VARCHAR(60) NOT NULL, 
    entity_type VARCHAR(40), 
    entity_id INTEGER, 
    ip_address VARCHAR(45), 
    details VARCHAR(500), 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE SET NULL
);

CREATE INDEX ix_audit_logs_action ON audit_logs (action);

CREATE INDEX ix_audit_logs_created_at ON audit_logs (created_at);

CREATE INDEX ix_audit_logs_user_id ON audit_logs (user_id);

CREATE TABLE dataset_records (
    id SERIAL NOT NULL, 
    disease_id INTEGER NOT NULL, 
    fingerprint VARCHAR(64) NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(disease_id) REFERENCES diseases (id) ON DELETE CASCADE, 
    UNIQUE (fingerprint)
);

CREATE INDEX ix_dataset_records_disease_id ON dataset_records (disease_id);

CREATE TABLE doctors (
    id SERIAL NOT NULL, 
    user_id INTEGER NOT NULL, 
    specialization_id INTEGER, 
    qualifications VARCHAR(255), 
    experience_years INTEGER NOT NULL, 
    consultation_fee NUMERIC(10, 2) NOT NULL, 
    location VARCHAR(200), 
    bio TEXT, 
    profile_image VARCHAR(300), 
    is_listed BOOLEAN NOT NULL, 
    is_sample BOOLEAN NOT NULL, 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(specialization_id) REFERENCES specializations (id) ON DELETE SET NULL, 
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE, 
    UNIQUE (user_id)
);

CREATE INDEX ix_doctors_consultation_fee ON doctors (consultation_fee);

CREATE INDEX ix_doctors_created_at ON doctors (created_at);

CREATE INDEX ix_doctors_specialization_id ON doctors (specialization_id);

CREATE TABLE emergency_contacts (
    id SERIAL NOT NULL, 
    user_id INTEGER NOT NULL, 
    name VARCHAR(120), 
    phone VARCHAR(20), 
    relationship VARCHAR(60), 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE, 
    UNIQUE (user_id)
);

CREATE INDEX ix_emergency_contacts_created_at ON emergency_contacts (created_at);

CREATE TABLE emergency_requests (
    id SERIAL NOT NULL, 
    user_id INTEGER NOT NULL, 
    latitude NUMERIC(9, 6), 
    longitude NUMERIC(9, 6), 
    accuracy_m INTEGER, 
    manual_location VARCHAR(400), 
    location_source VARCHAR(20) NOT NULL, 
    message VARCHAR(500), 
    status VARCHAR(20) NOT NULL, 
    info_snapshot JSON, 
    admin_note VARCHAR(500), 
    assigned_hospital_id INTEGER, 
    assigned_at TIMESTAMP WITHOUT TIME ZONE, 
    hospital_note VARCHAR(500), 
    handled_by_id INTEGER, 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(assigned_hospital_id) REFERENCES users (id) ON DELETE SET NULL, 
    FOREIGN KEY(handled_by_id) REFERENCES users (id) ON DELETE SET NULL, 
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE INDEX ix_emergency_requests_assigned_hospital_id ON emergency_requests (assigned_hospital_id);

CREATE INDEX ix_emergency_requests_created_at ON emergency_requests (created_at);

CREATE INDEX ix_emergency_requests_status ON emergency_requests (status);

CREATE INDEX ix_emergency_requests_user_id ON emergency_requests (user_id);

CREATE TABLE health_measurements (
    id SERIAL NOT NULL, 
    user_id INTEGER NOT NULL, 
    measured_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    systolic SMALLINT, 
    diastolic SMALLINT, 
    glucose NUMERIC(6, 1), 
    weight NUMERIC(5, 1), 
    heart_rate SMALLINT, 
    notes VARCHAR(500), 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE INDEX ix_health_measurements_created_at ON health_measurements (created_at);

CREATE INDEX ix_hm_user_time ON health_measurements (user_id, measured_at);

CREATE TABLE hospital_profiles (
    id SERIAL NOT NULL, 
    user_id INTEGER NOT NULL, 
    hospital_name VARCHAR(160) NOT NULL, 
    address VARCHAR(400) NOT NULL, 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE, 
    UNIQUE (user_id)
);

CREATE INDEX ix_hospital_profiles_created_at ON hospital_profiles (created_at);

CREATE TABLE medical_backgrounds (
    id SERIAL NOT NULL, 
    user_id INTEGER NOT NULL, 
    blood_group VARCHAR(5), 
    conditions TEXT, 
    allergies TEXT, 
    current_medications TEXT, 
    medical_history TEXT, 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE, 
    UNIQUE (user_id)
);

CREATE INDEX ix_medical_backgrounds_created_at ON medical_backgrounds (created_at);

CREATE TABLE medical_reports (
    id SERIAL NOT NULL, 
    user_id INTEGER NOT NULL, 
    original_filename VARCHAR(255) NOT NULL, 
    stored_filename VARCHAR(80) NOT NULL, 
    mime_type VARCHAR(50) NOT NULL, 
    file_size INTEGER NOT NULL, 
    category VARCHAR(50) NOT NULL, 
    category_confidence FLOAT, 
    patient_name VARCHAR(150), 
    name_needs_review BOOLEAN NOT NULL, 
    page_count INTEGER, 
    ocr_status VARCHAR(20) NOT NULL, 
    ocr_method VARCHAR(30), 
    ocr_error VARCHAR(500), 
    mean_confidence FLOAT, 
    low_confidence_words JSON, 
    extracted_text TEXT, 
    corrected_text TEXT, 
    structured_data JSON, 
    is_verified BOOLEAN NOT NULL, 
    processed_at TIMESTAMP WITHOUT TIME ZONE, 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE, 
    UNIQUE (stored_filename)
);

CREATE INDEX ix_medical_reports_created_at ON medical_reports (created_at);

CREATE INDEX ix_medical_reports_ocr_status ON medical_reports (ocr_status);

CREATE INDEX ix_medical_reports_user_id ON medical_reports (user_id);

CREATE TABLE medications (
    id SERIAL NOT NULL, 
    user_id INTEGER NOT NULL, 
    name VARCHAR(150) NOT NULL, 
    dosage VARCHAR(100) NOT NULL, 
    frequency VARCHAR(50) NOT NULL, 
    reminder_time TIME WITHOUT TIME ZONE NOT NULL, 
    start_date DATE NOT NULL, 
    end_date DATE, 
    notes VARCHAR(500), 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE INDEX ix_medications_created_at ON medications (created_at);

CREATE INDEX ix_medications_user_id ON medications (user_id);

CREATE TABLE notifications (
    id SERIAL NOT NULL, 
    user_id INTEGER NOT NULL, 
    category VARCHAR(30) NOT NULL, 
    title VARCHAR(150) NOT NULL, 
    message VARCHAR(500), 
    link VARCHAR(255), 
    is_read BOOLEAN NOT NULL, 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE INDEX ix_notif_user_read ON notifications (user_id, is_read);

CREATE INDEX ix_notifications_created_at ON notifications (created_at);

CREATE TABLE symptom_assessments (
    id SERIAL NOT NULL, 
    user_id INTEGER NOT NULL, 
    description TEXT NOT NULL, 
    onset VARCHAR(40), 
    duration VARCHAR(100), 
    severity VARCHAR(20), 
    progression VARCHAR(30), 
    experienced_before VARCHAR(10), 
    conditions TEXT, 
    medications TEXT, 
    allergies TEXT, 
    history TEXT, 
    risk_level VARCHAR(10) NOT NULL, 
    is_uncertain BOOLEAN NOT NULL, 
    recognized_symptoms JSON, 
    negated_symptoms JSON, 
    red_flags JSON, 
    risk_reasons JSON, 
    recommendations JSON, 
    engine_version VARCHAR(20), 
    ai_analysis JSON, 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE INDEX ix_symptom_assessments_created_at ON symptom_assessments (created_at);

CREATE INDEX ix_symptom_assessments_risk_level ON symptom_assessments (risk_level);

CREATE INDEX ix_symptom_assessments_user_id ON symptom_assessments (user_id);

CREATE TABLE user_profiles (
    id SERIAL NOT NULL, 
    user_id INTEGER NOT NULL, 
    gender VARCHAR(30), 
    address VARCHAR(400), 
    notify_medication BOOLEAN NOT NULL, 
    notify_appointments BOOLEAN NOT NULL, 
    notify_email BOOLEAN NOT NULL, 
    share_medical_in_emergency BOOLEAN NOT NULL, 
    share_phone_with_doctors BOOLEAN NOT NULL, 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE, 
    UNIQUE (user_id)
);

CREATE INDEX ix_user_profiles_created_at ON user_profiles (created_at);

CREATE TABLE appointments (
    id SERIAL NOT NULL, 
    patient_id INTEGER NOT NULL, 
    doctor_id INTEGER NOT NULL, 
    appt_date DATE NOT NULL, 
    start_time TIME WITHOUT TIME ZONE NOT NULL, 
    status VARCHAR(20) NOT NULL, 
    reason VARCHAR(500), 
    doctor_note VARCHAR(500), 
    slot_key VARCHAR(60), 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(doctor_id) REFERENCES doctors (id) ON DELETE CASCADE, 
    FOREIGN KEY(patient_id) REFERENCES users (id) ON DELETE CASCADE, 
    UNIQUE (slot_key)
);

CREATE INDEX ix_appointments_created_at ON appointments (created_at);

CREATE INDEX ix_appointments_status ON appointments (status);

CREATE INDEX ix_appt_doctor_date ON appointments (doctor_id, appt_date);

CREATE INDEX ix_appt_patient_date ON appointments (patient_id, appt_date);

CREATE TABLE assessment_results (
    id SERIAL NOT NULL, 
    assessment_id INTEGER NOT NULL, 
    rank SMALLINT NOT NULL, 
    condition_name VARCHAR(150) NOT NULL, 
    explanation TEXT, 
    matched_symptoms JSON, 
    caution TEXT, 
    source VARCHAR(200), 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(assessment_id) REFERENCES symptom_assessments (id) ON DELETE CASCADE
);

CREATE INDEX ix_assessment_results_assessment_id ON assessment_results (assessment_id);

CREATE TABLE dataset_record_symptoms (
    record_id INTEGER NOT NULL, 
    symptom_id INTEGER NOT NULL, 
    PRIMARY KEY (record_id, symptom_id), 
    FOREIGN KEY(record_id) REFERENCES dataset_records (id) ON DELETE CASCADE, 
    FOREIGN KEY(symptom_id) REFERENCES symptoms (id) ON DELETE CASCADE
);

CREATE TABLE doctor_availability (
    id SERIAL NOT NULL, 
    doctor_id INTEGER NOT NULL, 
    weekday SMALLINT NOT NULL, 
    start_time TIME WITHOUT TIME ZONE NOT NULL, 
    end_time TIME WITHOUT TIME ZONE NOT NULL, 
    slot_minutes SMALLINT NOT NULL, 
    is_active BOOLEAN NOT NULL, 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(doctor_id) REFERENCES doctors (id) ON DELETE CASCADE, 
    CONSTRAINT uq_availability_block UNIQUE (doctor_id, weekday, start_time)
);

CREATE INDEX ix_doctor_availability_created_at ON doctor_availability (created_at);

CREATE INDEX ix_doctor_availability_doctor_id ON doctor_availability (doctor_id);

CREATE TABLE medication_activities (
    id SERIAL NOT NULL, 
    medication_id INTEGER NOT NULL, 
    user_id INTEGER NOT NULL, 
    activity_date DATE NOT NULL, 
    status VARCHAR(10) NOT NULL, 
    recorded_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(medication_id) REFERENCES medications (id) ON DELETE CASCADE, 
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE INDEX ix_medication_activities_medication_id ON medication_activities (medication_id);

CREATE INDEX ix_medication_activities_user_id ON medication_activities (user_id);

CREATE TABLE ocr_extraction_results (
    id SERIAL NOT NULL, 
    report_id INTEGER NOT NULL, 
    position INTEGER NOT NULL, 
    test_name VARCHAR(150) NOT NULL, 
    value VARCHAR(50) NOT NULL, 
    unit VARCHAR(40), 
    reference_range VARCHAR(80), 
    flag VARCHAR(10), 
    confidence FLOAT, 
    low_confidence BOOLEAN NOT NULL, 
    is_verified BOOLEAN NOT NULL, 
    user_corrected BOOLEAN NOT NULL, 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    PRIMARY KEY (id), 
    FOREIGN KEY(report_id) REFERENCES medical_reports (id) ON DELETE CASCADE
);

CREATE INDEX ix_ocr_extraction_results_created_at ON ocr_extraction_results (created_at);

CREATE INDEX ix_ocr_extraction_results_report_id ON ocr_extraction_results (report_id);

INSERT INTO alembic_version (version_num) VALUES ('9f30742aa06a') RETURNING alembic_version.version_num;

-- Running upgrade 9f30742aa06a -> b41c7e2d9a10

ALTER TABLE medical_reports ADD COLUMN storage_backend VARCHAR(20) DEFAULT 'local' NOT NULL;

ALTER TABLE medical_reports ADD COLUMN report_date DATE;

ALTER TABLE medical_reports ADD COLUMN report_date_text VARCHAR(60);

ALTER TABLE medical_reports ADD COLUMN ai_assisted BOOLEAN DEFAULT false NOT NULL;

ALTER TABLE medical_reports ADD COLUMN review_notes JSON;

CREATE INDEX ix_medical_reports_user_category ON medical_reports (user_id, category);

ALTER TABLE ocr_extraction_results ADD COLUMN review_reason VARCHAR(200);

ALTER TABLE ocr_extraction_results ADD COLUMN section VARCHAR(30);

ALTER TABLE ocr_extraction_results ADD COLUMN source VARCHAR(10) DEFAULT 'ocr' NOT NULL;

DO $$
DECLARE t record;
BEGIN
  FOR t IN SELECT tablename FROM pg_tables WHERE schemaname = 'public' LOOP
    EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t.tablename);
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
      EXECUTE format('REVOKE ALL ON TABLE public.%I FROM anon', t.tablename);
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
      EXECUTE format('REVOKE ALL ON TABLE public.%I FROM authenticated', t.tablename);
    END IF;
  END LOOP;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
    REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM anon;
    ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM anon;
    ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM anon;
  END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
    REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM authenticated;
    ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM authenticated;
    ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM authenticated;
  END IF;
END $$;;

UPDATE alembic_version SET version_num='b41c7e2d9a10' WHERE alembic_version.version_num = '9f30742aa06a';

COMMIT;

