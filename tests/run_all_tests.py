"""
Master Test Runner for NMS Flora
Runs all test suites across calculation, lot allocation, billing periods, and storage.
"""

import unittest
import sys
import os

# Set root directory
project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(project_root, 'src'))
sys.path.insert(0, os.path.join(project_root, 'tests'))


def run_all_nms_flora_tests():
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()

    # Discover and add test modules
    from test_calculation import TestCalculationEngine
    from test_lot_allocation import TestLotAllocation
    from test_billing_cycles import TestBillingCycleEngine
    from test_storage_audit import TestStorageAudit
    from test_local_mirror import TestLocalMirror
    from test_csv_archive import TestCSVArchive
    from test_change_requests import TestApprovals
    from test_api_endpoints import TestAPIEndpoints
    from test_production_simulation import TestProductionDeployment
    from test_cycle_dispatch import TestCycleDispatch
    from test_dispatch_pdf import TestDispatchPDFAndWhatsApp
    from test_device_deployment import TestDeviceDeployment
    from test_sync_state import TestMultiDeviceSyncState
    from test_dealer_bill_persistence import TestDealerBillPersistence
    from test_multi_device_concurrency import TestMultiDeviceConcurrency
    from test_reliability_safety import TestReliabilityAndSafety
    from test_cycle_billing_pack import TestCycleBillingPrintPack
    from test_whatsapp_webhooks_costs import TestWhatsAppTemplatesWebhooksCosts
    from test_daily_notifications import TestDailyNotifications
    from test_multi_device_url_sync_ui import TestMultiDeviceUrlAndSyncUI
    from test_deployment_artifacts import TestDeploymentArtifacts

    suite.addTests(loader.loadTestsFromTestCase(TestCalculationEngine))
    suite.addTests(loader.loadTestsFromTestCase(TestLotAllocation))
    suite.addTests(loader.loadTestsFromTestCase(TestBillingCycleEngine))
    suite.addTests(loader.loadTestsFromTestCase(TestStorageAudit))
    suite.addTests(loader.loadTestsFromTestCase(TestLocalMirror))
    suite.addTests(loader.loadTestsFromTestCase(TestCSVArchive))
    suite.addTests(loader.loadTestsFromTestCase(TestApprovals))
    suite.addTests(loader.loadTestsFromTestCase(TestAPIEndpoints))
    suite.addTests(loader.loadTestsFromTestCase(TestProductionDeployment))
    suite.addTests(loader.loadTestsFromTestCase(TestCycleDispatch))
    suite.addTests(loader.loadTestsFromTestCase(TestDispatchPDFAndWhatsApp))
    suite.addTests(loader.loadTestsFromTestCase(TestDeviceDeployment))
    suite.addTests(loader.loadTestsFromTestCase(TestMultiDeviceSyncState))
    suite.addTests(loader.loadTestsFromTestCase(TestDealerBillPersistence))
    suite.addTests(loader.loadTestsFromTestCase(TestMultiDeviceConcurrency))
    suite.addTests(loader.loadTestsFromTestCase(TestReliabilityAndSafety))
    suite.addTests(loader.loadTestsFromTestCase(TestCycleBillingPrintPack))
    suite.addTests(loader.loadTestsFromTestCase(TestWhatsAppTemplatesWebhooksCosts))
    suite.addTests(loader.loadTestsFromTestCase(TestDailyNotifications))
    suite.addTests(loader.loadTestsFromTestCase(TestMultiDeviceUrlAndSyncUI))
    suite.addTests(loader.loadTestsFromTestCase(TestDeploymentArtifacts))

    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)

    print("\n" + "=" * 60)
    print("NMS FLORA - AGILE TEST VERIFICATION SUMMARY")
    print("=" * 60)
    print(f"Total Tests Run   : {result.testsRun}")
    print(f"Passed            : {result.testsRun - len(result.failures) - len(result.errors)}")
    print(f"Failures          : {len(result.failures)}")
    print(f"Errors            : {len(result.errors)}")
    print("=" * 60)

    if result.wasSuccessful():
        print("ALL AGILE SPRINT 1 TEST SUITES PASSED (100% SUCCESS)")
        return 0
    else:
        print("SOME TESTS FAILED - REVIEW REQUIRED")
        return 1


if __name__ == '__main__':
    exit_code = run_all_nms_flora_tests()
    sys.exit(exit_code)
