import runpy

# contract: G49-C1
def test_health_contract():
    runpy.run_path("verify_health.py")
