#!/usr/bin/env bash
# The clock's AWS IoT key and certificate, in certs/ (git-ignored).
#
#   tools/iot_certs.sh csr     new private key in certs/, and its certificate request
#                              in website-infra/iot/ (deploy ClockAlexa after this)
#   tools/iot_certs.sh fetch   after a deploy: download the signed certificate, the
#                              Amazon root CA and the IoT endpoint into certs/
#
# Then copy certs/ to the clock: python3 tools/run_iot_test.py does it and tests
# the connection. The private key never leaves this computer and the clock.
# Set WEBSITE_INFRA if that repo isn't at ~/Projects/website-infra.
set -euo pipefail
cd "$(dirname "$0")/.."
THING=ronklogan-presto-clock
REGION=us-east-1
INFRA=${WEBSITE_INFRA:-$HOME/Projects/website-infra}

mkdir -p certs && chmod 700 certs
umask 077
case "${1:-}" in
  csr)
    openssl ecparam -name prime256v1 -genkey -noout -out certs/device.key.pem
    openssl ec -in certs/device.key.pem -outform DER -out certs/device.key.der 2>/dev/null
    rm -f certs/device.crt.pem certs/device.crt.der
    (umask 022; openssl req -new -key certs/device.key.pem -subj "/CN=$THING" -out "$INFRA/iot/$THING.csr")
    echo "New key in certs/, request in $INFRA/iot/$THING.csr. Deploy ClockAlexa, then run: $0 fetch"
    ;;
  fetch)
    id=$(aws cloudformation describe-stacks --region $REGION --stack-name ClockAlexa \
      --query "Stacks[0].Outputs[?OutputKey=='CertificateId'].OutputValue" --output text)
    aws iot describe-certificate --region $REGION --certificate-id "$id" \
      --query certificateDescription.certificatePem --output text > certs/device.crt.pem
    openssl x509 -in certs/device.crt.pem -outform DER -out certs/device.crt.der
    # the certificate must belong to our key
    [ "$(openssl x509 -in certs/device.crt.pem -noout -pubkey)" = "$(openssl ec -in certs/device.key.pem -pubout 2>/dev/null)" ] \
      || { echo "certificate doesn't match certs/device.key.pem" >&2; exit 1; }
    security find-certificate -c "Amazon Root CA 1" -p /System/Library/Keychains/SystemRootCertificates.keychain > certs/AmazonRootCA1.pem
    openssl x509 -in certs/AmazonRootCA1.pem -outform DER -out certs/AmazonRootCA1.der
    aws iot describe-endpoint --region $REGION --endpoint-type iot:Data-ATS --query endpointAddress --output text > certs/endpoint.txt
    echo "certs/ is ready: $(openssl x509 -in certs/device.crt.pem -noout -subject -enddate | tr '\n' ' ')"
    ;;
  *)
    sed -n '2,11p' "$0"; exit 2 ;;
esac
