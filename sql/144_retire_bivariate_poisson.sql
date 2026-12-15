-- Preserve every version and its prediction history. No effect on a repeated run.
UPDATE model_versions
SET is_active = false
WHERE model_name = 'bivariate_poisson' AND is_active;
