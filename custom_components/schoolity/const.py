"""Konstanter för Schoolity."""
DOMAIN = "schoolity"
BASE = "https://www.schoolity.com"

CONF_STUDENT_ID = "student_id"
SCAN_MINUTES = 30
EVENT_NEW_MESSAGE = "schoolity_new_message"
EVENT_NEW_ASSIGNMENT = "schoolity_new_assignment"
GOAL_OK = "Når målen"

# GWT strong names / policy-hashar (avlästa 2026-12-15). Ändras om Schoolity
# släpper en ny version -> då syns "IncompatibleRemoteServiceException" i loggen.
HOME_MODULE = f"{BASE}/home/"
HOME_PERMUTATION = "9A8E1BF38232211BC5267A2C2D2441A6"
HOME_LOGIN_POLICY = "88A2176999334E26C50163800A326072"

APP_MODULE = f"{BASE}/appimpl/"
APP_PERMUTATION = "C4013CC2F30BBFCCCFFA890C12A3FC2C"
POLICY_RPC = "BE40447E98E8311E440E2E6B30209A1E"          # schoolutil.client.RPCService
POLICY_LOGIN = "F1B958B68E02FD7730EFDB229022C131"        # schoolutil.shared.interfaces.rpc.RPCServiceLogin
POLICY_APPLOGIN = "B513926F163D812BFCE0061F7360880F"     # schoolutil.client.interfaces.rpc.RPCServiceAppLogin
POLICY_ASSIGNMENT = "ADFC04B626EB7A0AB865962278B7438A"  # schoolutil.client.interfaces.rpc.RPCServiceAssignment
