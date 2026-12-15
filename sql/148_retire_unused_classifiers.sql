-- Disable old seed versions without deleting artifacts or prediction history.
UPDATE model_versions
SET is_active = false
WHERE is_active AND model_name IN (
    'adaboost_shadow',
    'extra_trees_shadow',
    'hist_gradient_boosting_shadow',
    'knn_shadow',
    'mlp_shadow',
    'naive_bayes_shadow',
    'random_forest_shadow',
    'svm_shadow',
    'xgboost_shadow'
);
