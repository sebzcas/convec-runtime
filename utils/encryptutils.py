from cryptography.fernet import Fernet, InvalidToken

import json


class CredentialCipher:
    @staticmethod
    def _get_fernet(key: str) -> Fernet:
        if not key:
            raise ValueError("Credential encryption key is required")

        try:
            return Fernet(key.encode("utf-8"))
        except (ValueError, TypeError) as e:
            raise ValueError("Invalid credential encryption key") from e

    @classmethod
    def encrypt(cls, credential: dict, key: str) -> str:
        if not isinstance(credential, dict):
            raise TypeError("Credential must be a dictionary")

        plaintext = json.dumps(credential, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return cls._get_fernet(key).encrypt(plaintext).decode("utf-8")

    @classmethod
    def decrypt(cls, encrypted_credential: str, key: str) -> dict:
        if not encrypted_credential:
            return dict()

        try:
            plaintext = cls._get_fernet(key).decrypt(encrypted_credential.encode("utf-8"))
        except InvalidToken as e:
            raise ValueError("Credential decryption failed: invalid ciphertext or encryption key") from e

        try:
            credential = json.loads(plaintext.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            raise ValueError("Decrypted credential is not valid JSON") from e

        if not isinstance(credential, dict):
            raise ValueError("Decrypted credential must be a JSON object")

        return credential


if __name__ == '__main__':
    thisKey = Fernet.generate_key().decode()
    print(f'Key: {thisKey}')

    thisPlaintext = {"username": "admin", "password": "secret"}
    print(f'Txt: {thisPlaintext}')

    thisEncrypted = CredentialCipher.encrypt(thisPlaintext, thisKey)
    print(f'Enc: {thisEncrypted}')

    thisDecrypted = CredentialCipher.decrypt(thisEncrypted, thisKey)
    print(f'Dec: {thisDecrypted}')
