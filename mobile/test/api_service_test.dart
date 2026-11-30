import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:skimtube/models/channel.dart';
import 'package:skimtube/models/video.dart';
import 'package:skimtube/services/api_service.dart';
import 'package:skimtube/services/caption_service.dart';

const channelId = 'UCBJycsmduvYEL83R_U4JriQ';

void main() {
  setUp(() => SharedPreferences.setMockInitialValues({}));

  test('getVideos sends only this device\'s channel IDs', () async {
    late Uri requested;
    final api = ApiService(client: MockClient((req) async {
      requested = req.url;
      return http.Response('[]', 200);
    }));
    await api.getVideos(channelIds: [channelId, 'UC2']);
    expect(requested.path, '/api/videos');
    expect(requested.queryParameters['channel_ids'], '$channelId,UC2');
  });

  test('getVideos skips the network when no channels are followed', () async {
    final api = ApiService(client: MockClient((_) async => fail('should not call the server')));
    expect(await api.getVideos(channelIds: []), isEmpty);
  });

  test('network failures become friendly ApiExceptions', () async {
    final api = ApiService(client: MockClient((_) async => throw http.ClientException('boom')));
    expect(
      () => api.getVideos(channelIds: [channelId]),
      throwsA(isA<ApiException>()
          .having((e) => e.isNetworkError, 'isNetworkError', true)
          .having((e) => e.message, 'message', isNot(contains('boom')))),
    );
  });

  test('addChannel sends one field and stores the resolved channel locally', () async {
    late Map<String, dynamic> body;
    final api = ApiService(client: MockClient((req) async {
      body = jsonDecode(req.body);
      return http.Response(
          jsonEncode({'id': 1, 'channel_id': channelId, 'name': 'Marques Brownlee', 'created_at': ''}), 200);
    }));
    final ch = await api.addChannel(' @MKBHD ');
    expect(body, {'channel_id': '@MKBHD'});
    expect(ch.name, 'Marques Brownlee');
    expect((await api.getLocalChannels()).single.channelId, channelId);
    await expectLater(api.addChannel('@MKBHD'), throwsA(isA<ApiException>()));
  });

  test('addChannel surfaces server validation messages and saves nothing', () async {
    final api = ApiService(client: MockClient((_) async =>
        http.Response(jsonEncode({'detail': "We couldn't find that YouTube channel."}), 404)));
    await expectLater(
      api.addChannel('@nope'),
      throwsA(isA<ApiException>().having((e) => e.message, 'message', contains("couldn't find"))),
    );
    expect(await api.getLocalChannels(), isEmpty);
  });

  test('rate limits map to a friendly message', () async {
    final api = ApiService(client: MockClient((_) async => http.Response('{"detail":"x"}', 429)));
    await expectLater(
      api.triggerSync([channelId]),
      throwsA(isA<ApiException>().having((e) => e.message, 'message', contains('too often'))),
    );
  });

  test('remove + restore keeps channel order', () async {
    final api = ApiService(client: MockClient((_) async => http.Response('[]', 200)));
    await api.saveLocalChannels([
      for (final n in ['a', 'b', 'c']) ChannelModel(id: 0, channelId: 'UC$n', name: n, createdAt: ''),
    ]);
    final removed = (await api.getLocalChannels())[1];
    final index = await api.removeChannel(removed.channelId);
    await api.restoreChannel(removed, index);
    expect((await api.getLocalChannels()).map((c) => c.name), ['a', 'b', 'c']);
  });

  test('bookmarks persist full copies on device', () async {
    final api = ApiService(client: MockClient((_) async => http.Response('[]', 200)));
    final v = VideoModel.fromJson({'video_id': 'dQw4w9WgXcQ', 'title': 't', 'summary_api': 'full'});
    await api.saveBookmarks([v]);
    final saved = await api.getBookmarks();
    expect(saved.single.summaryApi, 'full');
    expect(saved.single.isBookmarked, true);
  });

  test('summarizeVideo posts captions and treats 409 as already in progress', () async {
    SharedPreferences.setMockInitialValues({});
    final bodies = <String>[];
    var status = 409;
    final api = ApiService(client: MockClient((req) async {
      bodies.add(req.body);
      return status == 409
          ? http.Response('{"detail":"busy"}', 409)
          : http.Response(jsonEncode({'video_id': 'ppppppppppp', 'summary_status': 'ready', 'short_summary': 'S'}), 200);
    }));
    expect(await api.summarizeVideo('ppppppppppp', transcript: 'words'), isNull);
    status = 200;
    final video = await api.summarizeVideo('ppppppppppp');
    expect(video!.isPending, isFalse);
    expect(jsonDecode(bodies.first)['transcript'], 'words');
    expect(jsonDecode(bodies.last), isEmpty);
  });

  test('the private access key is sent with every request', () async {
    SharedPreferences.setMockInitialValues({});
    final keys = <String?>[];
    final api = ApiService(
        appKey: 'secret',
        client: MockClient((req) async {
          keys.add(req.headers['X-App-Key']);
          return http.Response('{"status":"online"}', 200);
        }));
    await api.checkHealth();
    await api.summarizeVideo('ppppppppppp').catchError((_) => null);
    expect(keys, ['secret', 'secret']);
  });

  test('captions get a [m:ss] marker about every 30 seconds', () {
    final text = withTimestamps([
      (Duration.zero, 'Hello'),
      (const Duration(seconds: 10), 'world'),
      (const Duration(seconds: 31), 'next'),
      (const Duration(hours: 1, minutes: 2, seconds: 5), 'late'),
    ]);
    expect(text, '[0:00] Hello world [0:31] next [1:02:05] late');
  });
}
