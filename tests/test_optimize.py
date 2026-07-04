"""Kelly objective and gradient consistency."""

import numpy as np
import pytest

from kellyfolio.core import optimize


def test_objective_and_gradient_agree_on_bankruptcy_paths():
	# One path drives 1+port below the log floor. The linear-extended objective
	# must still match the analytic gradient there (a flat clamp would not),
	# otherwise SLSQP's line search stalls exactly where it must retreat from ruin.
	R = np.array([[0.5], [-1.5], [0.02]])
	w = np.array([0.9])
	rf = 0.01
	port_worst = 0.9 * -1.5 + (1 - 0.9) * rf
	assert 1.0 + port_worst < optimize.LOG_FLOOR      # the extension is exercised

	eps = 1e-7
	analytic = optimize.neg_growth_grad(w, R, rf)[0]
	numeric = (
		optimize.neg_growth(w + eps, R, rf) - optimize.neg_growth(w - eps, R, rf)
	) / (2 * eps)
	assert analytic == pytest.approx(numeric, rel=1e-5)


def test_objective_and_gradient_agree_on_normal_paths():
	R = np.array([[0.05, -0.02], [-0.03, 0.04], [0.01, 0.00]])
	w = np.array([0.3, 0.2])
	rf = 0.008
	eps = 1e-7
	grad = optimize.neg_growth_grad(w, R, rf)
	for i in range(2):
		bump = np.zeros(2)
		bump[i] = eps
		numeric = (
			optimize.neg_growth(w + bump, R, rf) - optimize.neg_growth(w - bump, R, rf)
		) / (2 * eps)
		assert grad[i] == pytest.approx(numeric, rel=1e-5)


def test_growth_log_is_continuous_at_the_floor():
	f = optimize.LOG_FLOOR
	below, above = optimize.growth_log(np.array([f * (1 - 1e-9), f * (1 + 1e-9)]))
	assert below == pytest.approx(above, abs=1e-6)
	# Strictly increasing through the floor: ruin paths stay penalized, not flat.
	xs = np.array([-0.5, 0.0, f, 0.5])
	assert np.all(np.diff(optimize.growth_log(xs)) > 0)


def test_growth_log_equals_log_above_floor():
	xs = np.array([0.5, 1.0, 2.0])
	assert optimize.growth_log(xs) == pytest.approx(np.log(xs))
