"""Publish only immutable release objects and verify anonymous HTTPS reads."""
import hashlib
import json
import os
from pathlib import Path
import re
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def upload(client, bucket, region, folder):
    if not re.fullmatch('[a-z0-9][a-z0-9-]{1,61}[a-z0-9]', bucket) or not re.fullmatch('[a-z0-9-]+', region):
        raise ValueError('Invalid bucket or region')
    manifest = json.loads((folder / 'manifest.json').read_bytes())
    version = manifest['release']
    if not re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9._-]{0,80}', version) or folder.name != version:
        raise ValueError('Invalid release')
    endpoint = f'https://{bucket}.{region}.your-objectstorage.com'
    opener = urllib.request.build_opener(NoRedirect)
    for name, metadata in {**manifest['files'], 'manifest.json': {'mime': 'application/json'}}.items():
        if not re.fullmatch('[a-z][a-z0-9.-]*', name):
            raise ValueError('Invalid object name')
        body = (folder / name).read_bytes()
        digest = hashlib.sha256(body).hexdigest()
        if name != 'manifest.json' and digest != metadata['sha256']:
            raise ValueError(f'Bad checksum for {name}')
        key = f'releases/{version}/{name}'
        try:
            head = client.head_object(Bucket=bucket, Key=key)
        except client.exceptions.ClientError as error:
            if error.response['ResponseMetadata']['HTTPStatusCode'] != 404:
                raise
            client.put_object(Bucket=bucket, Key=key, ContentType=metadata['mime'], Body=body,
                              CacheControl=('public, max-age=31536000, immutable, no-transform'
                                            if metadata.get('immutable') else 'no-store, no-transform'),
                              Metadata={'sha256': digest}, IfNoneMatch='*')
        else:
            if head['Metadata'].get('sha256') != digest:
                raise ValueError(f'Refusing to overwrite {name}')
        with opener.open(f'{endpoint}/{key}', timeout=20) as response:
            if (response.status != 200 or response.headers.get_content_type() != metadata['mime'].split(';')[0]
                    or response.read(len(body) + 1) != body):
                raise ValueError(f'Unexpected response for {name}')
        print(digest, key)


if __name__ == '__main__':
    import boto3
    from botocore.config import Config
    location = os.environ['HETZNER_REGION']
    if not re.fullmatch('[a-z0-9-]+', location):
        raise ValueError('Invalid location')
    store = boto3.client('s3', region_name=location, endpoint_url=f'https://{location}.your-objectstorage.com',
                         config=Config(request_checksum_calculation='when_required',
                                       response_checksum_validation='when_required'))
    upload(store, os.environ['VIEWER_BUCKET'], location, Path('dist/viewer/releases') / os.environ['VERSION'])
