import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:image/image.dart' as img;
import 'package:kylin_ocr/kylin_ocr.dart';

Uint8List tinyPng() => img.encodePng(img.Image(width: 1, height: 1));

void main() {
  group('Vendor identities and auth', () {
    test('DeepSeek contract matches the verified docs', () {
      const profile = DeepSeekVisionProfile();
      expect(profile.id, 'deepseek-vision');
      expect(profile.vendorModelId, 'deepseek-flash');
      expect(profile.endpoint, 'https://api.deepseek.com');
      expect(profile.credentialEnvVar, 'DEEPSEEK_API_KEY');
      expect(profile.authScheme, VendorAuthScheme.bearer);
      expect(profile.authHeaders('k')['Authorization'], 'Bearer k');
      expect(profile.capabilities.hasBbox, isFalse);
      expect(profile.capabilities.hasConfidence, isFalse);
      expect(profile.capabilities.supportsPdf, isFalse);
      expect(profile.capabilities.maxImageBytes, 32 * 1024 * 1024);
    });

    test('GLM-OCR contract matches the verified API reference', () {
      const profile = GlmOcrProfile();
      expect(profile.id, 'glm-ocr');
      expect(profile.vendorModelId, 'glm-ocr');
      expect(profile.endpoint, 'https://open.bigmodel.cn');
      expect(profile.credentialEnvVar, 'GLM_API_KEY');
      expect(profile.authScheme, VendorAuthScheme.bearer);
      expect(profile.authHeaders('k')['Authorization'], 'Bearer k');
      expect(profile.capabilities.hasBbox, isFalse);
      expect(profile.capabilities.hasConfidence, isFalse);
      expect(profile.capabilities.supportsPdf, isTrue);
      expect(profile.capabilities.maxImageBytes, 10 * 1024 * 1024);
      expect(profile.capabilities.maxPdfBytes, 50 * 1024 * 1024);
      expect(profile.capabilities.maxPages, 100);
    });

    test('GLM-OCR raw-key auth remains available for the guide form', () {
      const profile = GlmOcrProfile(authScheme: VendorAuthScheme.rawKey);
      expect(profile.authHeaders('k')['Authorization'], 'k');
    });
  });

  group('DeepSeek adapter', () {
    const profile = DeepSeekVisionProfile();

    test('builds POST /chat/completions with a base64 image_url', () {
      final request = profile.buildRequest(
        CloudInput(
          sourcePath: '/tmp/a.png',
          bytes: tinyPng(),
          mimeType: 'image/png',
        ),
      );

      expect(request.uri.path, '/chat/completions');
      final body = jsonDecode(request.jsonBody) as Map<String, dynamic>;
      expect(body['model'], 'deepseek-flash');
      final content = (body['messages'] as List).first['content'] as List;
      expect(content[1]['type'], 'image_url');
      expect(
        content[1]['image_url']['url'],
        startsWith('data:image/png;base64,'),
      );
      expect(request.uri.path, isNot(contains('/recognize')));
    });

    test('parses free-form text into blocks without inventing fields', () {
      final blocks = profile.parseResponse(<String, dynamic>{
        'choices': <dynamic>[
          <String, dynamic>{
            'message': <String, dynamic>{'content': 'line one\nline two'},
          },
        ],
      });

      expect(blocks.map((b) => b.text), <String>['line one', 'line two']);
      for (final block in blocks) {
        expect(block.bbox, <int>[0, 0, 0, 0]);
        expect(block.confidence, 0.0);
      }
    });

    test('parses a JSON text array when the vendor returns one', () {
      final blocks = profile.parseResponse(<String, dynamic>{
        'choices': <dynamic>[
          <String, dynamic>{
            'message': <String, dynamic>{
              'content': '[{"text":"a\\nb"},{"text":"c"}]',
            },
          },
        ],
      });

      expect(blocks.map((b) => b.text), <String>['a', 'b', 'c']);
    });

    test('rejects PDF, oversized images and oversized dimensions', () {
      expect(
        () => profile.validateInput(
          const CloudInput(
            sourcePath: '/tmp/a.pdf',
            bytes: <int>[0],
            mimeType: 'application/pdf',
          ),
        ),
        throwsA(isA<StateError>().having((e) => e.message, 'message',
            contains('does not accept PDF'))),
      );

      expect(
        () => profile.validateInput(
          CloudInput(
            sourcePath: '/tmp/big.png',
            bytes: Uint8List(32 * 1024 * 1024 + 1),
            mimeType: 'image/png',
          ),
        ),
        throwsA(isA<StateError>().having((e) => e.message, 'message',
            contains('32 MiB'))),
      );

      final wide = img.encodePng(img.Image(width: 8193, height: 1));
      expect(
        () => profile.validateInput(
          CloudInput(sourcePath: '/tmp/wide.png', bytes: wide, mimeType: 'image/png'),
        ),
        throwsA(isA<StateError>().having((e) => e.message, 'message',
            contains('8192'))),
      );
    });
  });

  group('GLM-OCR adapter', () {
    const profile = GlmOcrProfile();

    test('builds POST /api/paas/v4/layout_parsing with inline base64', () {
      final request = profile.buildRequest(
        CloudInput(
          sourcePath: '/tmp/a.png',
          bytes: tinyPng(),
          mimeType: 'image/png',
        ),
      );

      expect(request.uri.path, '/api/paas/v4/layout_parsing');
      final body = jsonDecode(request.jsonBody) as Map<String, dynamic>;
      expect(body['model'], 'glm-ocr');
      expect(body['file'], startsWith('data:image/png;base64,'));
      expect(request.uri.path, isNot(contains('/recognize')));
    });

    test('passes a public URL through without base64', () {
      final request = profile.buildRequest(
        const CloudInput(
          sourcePath: 'https://example.com/a.png',
          bytes: <int>[],
          mimeType: 'image/png',
        ),
      );

      expect(
        (jsonDecode(request.jsonBody) as Map<String, dynamic>)['file'],
        'https://example.com/a.png',
      );
    });

    test('parses layout_details in page order and falls back to markdown', () {
      final blocks = profile.parseResponse(<String, dynamic>{
        'layout_details': <dynamic>[
          <dynamic>[
            <String, dynamic>{'content': 'first\nsecond'},
            <String, dynamic>{'content': 'third line'},
          ],
          <dynamic>[
            <String, dynamic>{'content': 'third'},
          ],
        ],
      });
      expect(blocks.map((b) => b.text),
          <String>['first', 'second', 'third line', 'third']);
      expect(blocks.first.bbox, <int>[0, 0, 0, 0]);

      final markdown = profile.parseResponse(<String, dynamic>{
        'md_results': '# Title\nBody text',
      });
      expect(markdown.map((b) => b.text), <String>['# Title', 'Body text']);
    });

    test('enforces image, PDF and page limits', () {
      expect(
        () => profile.validateInput(
          CloudInput(
            sourcePath: '/tmp/big.png',
            bytes: Uint8List(10 * 1024 * 1024 + 1),
            mimeType: 'image/png',
          ),
        ),
        throwsA(isA<StateError>().having((e) => e.message, 'message',
            contains('10 MB'))),
      );

      expect(
        () => profile.validateInput(
          const CloudInput(
            sourcePath: '/tmp/a.pdf',
            bytes: <int>[0],
            mimeType: 'application/pdf',
          ),
        ),
        throwsA(isA<StateError>().having((e) => e.message, 'message',
            contains('page count is required'))),
      );

      expect(
        () => profile.validateInput(
          const CloudInput(
            sourcePath: '/tmp/a.pdf',
            bytes: <int>[0],
            mimeType: 'application/pdf',
            pageCount: 101,
          ),
        ),
        throwsA(isA<StateError>().having((e) => e.message, 'message',
            contains('100 pages'))),
      );

      expect(
        () => profile.validateInput(
          CloudInput(
            sourcePath: '/tmp/big.pdf',
            bytes: Uint8List(50 * 1024 * 1024 + 1),
            mimeType: 'application/pdf',
            pageCount: 1,
          ),
        ),
        throwsA(isA<StateError>().having((e) => e.message, 'message',
            contains('50 MB'))),
      );

      expect(
        () => profile.validateInput(
          const CloudInput(
            sourcePath: '/tmp/a.gif',
            bytes: <int>[0],
            mimeType: 'image/gif',
          ),
        ),
        throwsA(isA<StateError>().having((e) => e.message, 'message',
            contains('JPG or PNG'))),
      );
    });
  });

  group('CloudOcrProvider case #1 dispatch', () {
    late Directory dir;
    late File image;

    setUp(() {
      dir = Directory.systemTemp.createTempSync('kylin_cloud_');
      image = File('${dir.path}/a.png')..writeAsBytesSync(tinyPng());
    });

    tearDown(() {
      if (dir.existsSync()) dir.deleteSync(recursive: true);
    });

    test('refuses to run without a VendorProfile (no /recognize fallback)', () async {
      var calls = 0;
      final provider = CloudOcrProvider(
        endpoint: 'https://example.com',
        apiKey: 'k',
        httpClient: MockClient((request) async {
          calls++;
          return http.Response('{}', 200);
        }),
      );

      await expectLater(
        () => provider.recognize(image.path),
        throwsA(isA<StateError>().having((e) => e.message, 'message',
            allOf(contains('no VendorProfile'), contains('/recognize'))),
        ),
      );
      expect(calls, 0);
    });

    test('dispatches DeepSeek to /chat/completions and audits the send', () async {
      http.Request? sent;
      final audit = <CloudAuditEntry>[];
      final provider = CloudOcrProvider(
        endpoint: 'http://127.0.0.1:9090/',
        apiKey: 'k',
        vendorProfile: const DeepSeekVisionProfile(),
        auditSink: audit.add,
        fixtureGuard: SyntheticFixtureGuard(
          allowedPaths: <String>{image.path},
        ),
        httpClient: MockClient((request) async {
          sent = request;
          return http.Response(
            jsonEncode(<String, dynamic>{
              'choices': <dynamic>[
                <String, dynamic>{
                  'message': <String, dynamic>{'content': 'hello'},
                },
              ],
            }),
            200,
          );
        }),
      );

      final blocks = await provider.recognize(image.path);

      expect(sent!.url.path, '/chat/completions');
      expect(sent!.url.host, '127.0.0.1');
      expect(sent!.headers['Authorization'], 'Bearer k');
      expect(jsonDecode(sent!.body)['model'], 'deepseek-flash');
      expect(blocks.single.text, 'hello');
      expect(audit.single.providerId, 'deepseek-vision');
      expect(audit.single.sourcePath, image.path);
      expect(audit.single.timestamp.isUtc, isTrue);
    });

    test('dispatches GLM-OCR to /api/paas/v4/layout_parsing', () async {
      http.Request? sent;
      final provider = CloudOcrProvider(
        endpoint: 'http://127.0.0.1:9090',
        apiKey: 'k',
        vendorProfile: const GlmOcrProfile(),
        auditSink: (_) {},
        fixtureGuard: SyntheticFixtureGuard(
          allowedPaths: <String>{image.path},
        ),
        httpClient: MockClient((request) async {
          sent = request;
          return http.Response(
            jsonEncode(<String, dynamic>{
              'layout_details': <dynamic>[
                <dynamic>[
                  <String, dynamic>{'content': 'glm text'},
                ],
              ],
            }),
            200,
          );
        }),
      );

      final blocks = await provider.recognize(image.path);

      expect(sent!.url.path, '/api/paas/v4/layout_parsing');
      expect(blocks.single.text, 'glm text');
    });

    test('supplies the declared PDF page count to the GLM adapter', () async {
      final pdf = File('${dir.path}/a.pdf')
        ..writeAsBytesSync(<int>[0x25, 0x50, 0x44, 0x46]);
      http.Request? sent;
      final provider = CloudOcrProvider(
        endpoint: 'http://127.0.0.1:9090',
        apiKey: 'k',
        vendorProfile: const GlmOcrProfile(),
        auditSink: (_) {},
        fixtureGuard: SyntheticFixtureGuard(
          allowedPaths: <String>{pdf.path},
        ),
        pdfPageCount: 1,
        httpClient: MockClient((request) async {
          sent = request;
          return http.Response(
            jsonEncode(<String, dynamic>{'md_results': 'pdf text'}),
            200,
          );
        }),
      );

      final blocks = await provider.recognize(pdf.path);

      expect(sent!.body, contains('data:application/pdf;base64,'));
      expect(blocks.single.text, 'pdf text');
    });

    test('blocks uploads outside the synthetic allow-list', () async {
      var calls = 0;
      final provider = CloudOcrProvider(
        endpoint: 'http://127.0.0.1:9090',
        apiKey: 'k',
        vendorProfile: const DeepSeekVisionProfile(),
        auditSink: (_) {},
        fixtureGuard: SyntheticFixtureGuard(
          allowedPaths: <String>{'${dir.path}/allowed.png'},
        ),
        httpClient: MockClient((request) async {
          calls++;
          return http.Response('{}', 200);
        }),
      );

      await expectLater(
        () => provider.recognize(image.path),
        throwsA(isA<StateError>().having((e) => e.message, 'message',
            contains('not an allow-listed synthetic fixture'))),
      );
      expect(calls, 0);
    });

    test('requires a guard and an audit sink when a profile is selected',
        () async {
      await expectLater(
        () => CloudOcrProvider(
          apiKey: 'k',
          vendorProfile: const DeepSeekVisionProfile(),
          auditSink: (_) {},
        ).recognize(image.path),
        throwsA(isA<StateError>().having((e) => e.message, 'message',
            contains('SyntheticFixtureGuard is required'))),
      );

      await expectLater(
        () => CloudOcrProvider(
          apiKey: 'k',
          vendorProfile: const DeepSeekVisionProfile(),
          fixtureGuard: SyntheticFixtureGuard(
            allowedPaths: <String>{image.path},
          ),
        ).recognize(image.path),
        throwsA(isA<StateError>().having((e) => e.message, 'message',
            contains('auditSink is required'))),
      );
    });

    test('OcrEngine wires the cloud profile and keeps unmeasured confidence',
        () async {
      final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      addTearDown(() => server.close(force: true));
      server.listen((request) async {
        request.response.headers.contentType = ContentType.json;
        request.response.write(jsonEncode(<String, dynamic>{
          'choices': <dynamic>[
            <String, dynamic>{
              'message': <String, dynamic>{'content': 'engine line'},
            },
          ],
        }));
        await request.response.close();
      });

      final audit = <CloudAuditEntry>[];
      final engine = OcrEngine(
        config: OcrConfig(
          preferred: OcrEngineType.cloud,
          cloudEndpoint: 'http://127.0.0.1:${server.port}',
          cloudApiKey: 'k',
          cloudVendorProfile: const DeepSeekVisionProfile(),
          cloudFixtureGuard: SyntheticFixtureGuard(
            allowedPaths: <String>{image.path},
          ),
          cloudAuditSink: audit.add,
        ),
      );

      final blocks = await engine.recognize(image.path);

      expect(blocks.single.text, 'engine line');
      expect(blocks.single.confidence, 0.0);
      expect(audit.single.providerId, 'deepseek-vision');
    });

    test('reports availability only when the channel is fully configured',
        () async {
      expect(
        await CloudOcrProvider(
          endpoint: 'https://api.deepseek.com',
          apiKey: 'k',
          vendorProfile: const DeepSeekVisionProfile(),
          auditSink: (_) {},
          fixtureGuard: SyntheticFixtureGuard(
            allowedPaths: <String>{'/tmp/a.png'},
          ),
        ).isAvailable(),
        isTrue,
      );
      expect(
        await CloudOcrProvider(
          endpoint: 'https://api.deepseek.com',
          apiKey: 'k',
          vendorProfile: const DeepSeekVisionProfile(),
        ).isAvailable(),
        isFalse,
      );
      expect(
        await CloudOcrProvider(
          endpoint: 'https://api.deepseek.com',
          apiKey: 'k',
        ).isAvailable(),
        isFalse,
      );
      expect(await CloudOcrProvider().isAvailable(), isFalse);
    });

    test('resolves the API key from the profile env var when none is passed',
        () async {
      http.Request? sent;
      final provider = CloudOcrProvider(
        vendorProfile: const DeepSeekVisionProfile(),
        auditSink: (_) {},
        fixtureGuard: SyntheticFixtureGuard(
          allowedPaths: <String>{image.path},
        ),
        envReader: (name) =>
            name == 'DEEPSEEK_API_KEY' ? 'env-key' : null,
        httpClient: MockClient((request) async {
          sent = request;
          return http.Response(
            jsonEncode(<String, dynamic>{
              'choices': <dynamic>[
                <String, dynamic>{
                  'message': <String, dynamic>{'content': 'env line'},
                },
              ],
            }),
            200,
          );
        }),
      );

      final blocks = await provider.recognize(image.path);

      expect(sent!.url.host, 'api.deepseek.com');
      expect(sent!.headers['Authorization'], 'Bearer env-key');
      expect(blocks.single.text, 'env line');
    });
  });
}
