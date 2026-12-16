"""CloudFormation custom resource: configure the Cognito user pool's Google identity provider from SSM.

The Google OAuth client id (/recipeagent/web/google_client_id) and secret (/recipeagent/google-oauth, JSON with
`client_secret`) are SecureStrings, which CloudFormation can't pass to AWS::Cognito::UserPoolIdentityProvider —
so this creates/updates the "Google" provider through the API. Nothing secret is returned, logged or stored in
the template. Properties: UserPoolId, ClientIdParam, SecretParam.
"""

from __future__ import annotations

import json
import logging

import boto3

from recipeagent.handlers.site_deployer import _respond

log = logging.getLogger()
log.setLevel(logging.INFO)
PROVIDER = "Google"


def configure(props: dict, ssm=None, cognito=None) -> str:
    ssm = ssm or boto3.client("ssm")
    cognito = cognito or boto3.client("cognito-idp")
    client_id = ssm.get_parameter(Name=props["ClientIdParam"], WithDecryption=True)["Parameter"]["Value"].strip()
    secret = json.loads(ssm.get_parameter(Name=props["SecretParam"], WithDecryption=True)["Parameter"]["Value"])
    details = {"client_id": client_id, "client_secret": secret["client_secret"], "authorize_scopes": "openid email profile"}
    mapping = {"email": "email", "email_verified": "email_verified", "name": "name"}
    pool = props["UserPoolId"]
    try:
        cognito.describe_identity_provider(UserPoolId=pool, ProviderName=PROVIDER)
        cognito.update_identity_provider(UserPoolId=pool, ProviderName=PROVIDER, ProviderDetails=details,
                                         AttributeMapping=mapping)
        return "updated"
    except cognito.exceptions.ResourceNotFoundException:
        cognito.create_identity_provider(UserPoolId=pool, ProviderName=PROVIDER, ProviderType="Google",
                                         ProviderDetails=details, AttributeMapping=mapping)
        return "created"


def handler(event, _context):
    try:
        if event["RequestType"] in ("Create", "Update"):
            log.info(json.dumps({"event": "google_idp", "result": configure(event["ResourceProperties"])}))
        elif event["RequestType"] == "Delete":
            try:
                boto3.client("cognito-idp").delete_identity_provider(
                    UserPoolId=event["ResourceProperties"]["UserPoolId"], ProviderName=PROVIDER)
            except Exception:
                log.info(json.dumps({"event": "google_idp_delete_skipped"}))
        _respond(event, "SUCCESS", physical_id="google-idp", data={"ProviderName": PROVIDER})
    except Exception as e:
        log.exception("google idp setup failed")
        _respond(event, "FAILED", f"{type(e).__name__}")       # never echo details (could include config)
