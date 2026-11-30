import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:skimtube/main.dart';
import 'package:skimtube/providers/app_provider.dart';
import 'package:skimtube/services/api_service.dart';

const channelJson = '[{"id":1,"channel_id":"UCBJycsmduvYEL83R_U4JriQ","name":"Marques Brownlee","created_at":""}]';

Map<String, dynamic> video(String id) => {
      'id': 1,
      'video_id': id,
      'channel_id': 'UCBJycsmduvYEL83R_U4JriQ',
      'channel_name': 'Marques Brownlee',
      'title': 'Video $id',
      'published_at': '2026-07-31T12:00:00+00:00',
      'thumbnail_url': '',
      'short_summary': 'Summary for $id',
      'content_type': 'tech',
    };

Future<void> pumpApp(WidgetTester tester, http.Client client) async {
  final provider = AppProvider(apiService: ApiService(client: client), autoLoad: false);
  await tester.pumpWidget(SkimTubeApp(providerFactory: () => provider));
  await provider.init();
  await tester.pump();
}

void main() {
  testWidgets('first launch shows onboarding without calling the server', (tester) async {
    SharedPreferences.setMockInitialValues({});
    await pumpApp(tester, MockClient((_) async => fail('no network expected')));
    expect(find.text('Set Up Feed — Add Channels'), findsOneWidget);
  });

  testWidgets('offline shows a friendly error with retry', (tester) async {
    SharedPreferences.setMockInitialValues({'local_channels_json': channelJson});
    await pumpApp(tester, MockClient((_) async => throw http.ClientException('socket')));
    expect(find.text("Can't reach SkimTube"), findsOneWidget);
    expect(find.text('Try again'), findsOneWidget);
    expect(find.textContaining('socket'), findsNothing);
  });

  testWidgets('feed renders cards with labelled 48dp actions', (tester) async {
    SharedPreferences.setMockInitialValues({'local_channels_json': channelJson});
    await pumpApp(tester, MockClient((_) async => http.Response(jsonEncode([video('aaaaaaaaaaa')]), 200)));
    await tester.pump();
    expect(find.text('Video aaaaaaaaaaa'), findsOneWidget);
    for (final label in ['Bookmark', 'Share', 'Read summary aloud', 'Watch on YouTube', 'Settings']) {
      final button = find.byTooltip(label);
      expect(button, findsOneWidget, reason: label);
      final size = tester.getSize(button);
      expect(size.width >= 48 && size.height >= 48, isTrue, reason: '$label is $size');
    }

    await tester.tap(find.byTooltip('Bookmark'));
    await tester.pump();
    expect(find.byTooltip('Remove bookmark'), findsOneWidget);
    final prefs = await SharedPreferences.getInstance();
    expect(prefs.getString('local_bookmarks_json'), contains('aaaaaaaaaaa'));
  });

  testWidgets('removing a channel asks for confirmation and can be undone', (tester) async {
    SharedPreferences.setMockInitialValues({'local_channels_json': channelJson});
    await pumpApp(tester, MockClient((_) async => http.Response('[]', 200)));
    await tester.pump();
    await tester.tap(find.byTooltip('Settings'));
    await tester.pumpAndSettle();

    await tester.tap(find.byTooltip('Remove Marques Brownlee'));
    await tester.pumpAndSettle();
    expect(find.text('Remove channel?'), findsOneWidget);
    await tester.tap(find.widgetWithText(FilledButton, 'Remove'));
    await tester.pumpAndSettle();
    expect(find.text('UCBJycsmduvYEL83R_U4JriQ'), findsNothing);

    await tester.tap(find.text('UNDO'));
    await tester.pumpAndSettle();
    expect(find.text('UCBJycsmduvYEL83R_U4JriQ'), findsOneWidget);
  });

  testWidgets('add-channel dialog has a single field and shows server errors inline', (tester) async {
    SharedPreferences.setMockInitialValues({});
    await pumpApp(
        tester, MockClient((_) async => http.Response('{"detail":"We couldn\'t find that YouTube channel."}', 404)));
    await tester.tap(find.text('Set Up Feed — Add Channels'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Add channel'));
    await tester.pumpAndSettle();
    expect(find.byType(TextField), findsOneWidget);
    await tester.enterText(find.byType(TextField), '@nope');
    await tester.tap(find.widgetWithText(FilledButton, 'Add'));
    await tester.pumpAndSettle();
    expect(find.text("We couldn't find that YouTube channel."), findsOneWidget);
  });
}
