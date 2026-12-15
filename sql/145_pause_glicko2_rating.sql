-- Preserve every version and its prediction history. No effect on a repeated run.
UPDATE model_versions
SET is_active = false
WHERE model_name = 'glicko2_rating' AND is_active;
