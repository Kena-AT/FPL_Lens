import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import '../../../core/formatting/app_formatters.dart';
import '../../../core/theme/app_colors.dart';
import '../../../core/theme/text_styles.dart';
import '../../../core/theme/tokens.dart';
import '../../../core/widgets/app_button.dart';
import '../../../core/widgets/freshness_label.dart';
import '../../../core/widgets/stat_tile.dart';
import '../../lineup/providers/lineup_provider.dart';
import '../../squad/providers/squad_provider.dart';

class HomeScreen extends ConsumerWidget {
  const HomeScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final colors = AppColors.of(context);
    final squadState = ref.watch(squadNotifierProvider);
    final lineupState = ref.watch(lineupNotifierProvider);
    final nextGw = squadState.nextGameweek ?? squadState.currentGameweek;
    final projectedXp = lineupState.result?.totalExpectedPoints;
    final projectedText = projectedXp != null ? '${projectedXp.toStringAsFixed(1)} xP' : '--';

    // Calculate deadline countdown
    String countdownStr = 'TBD';
    String deadlineDateStr = '';
    bool isDeadlinePassed = false;
    if (nextGw?.deadlineTime != null) {
      final diff = nextGw!.deadlineTime!.difference(DateTime.now());
      isDeadlinePassed = diff.isNegative;
      countdownStr = isDeadlinePassed ? 'Deadline passed' : AppFormatters.formatCountdown(diff);
      deadlineDateStr =
          '${nextGw.deadlineTime!.day} ${_monthName(nextGw.deadlineTime!.month)} ${nextGw.deadlineTime!.hour.toString().padLeft(2, '0')}:${nextGw.deadlineTime!.minute.toString().padLeft(2, '0')} UTC';
    }

    final totalSquadValueTenths = squadState.squad.fold<int>(
      0,
      (sum, p) => sum + p.nowCostTenths,
    );
    final effectiveSquadValue = squadState.squadValueTenths > 0
        ? squadState.squadValueTenths
        : (totalSquadValueTenths > 0 ? totalSquadValueTenths : 1000);

    return Scaffold(
      backgroundColor: colors.bgBase,
      appBar: AppBar(
        title: Text('Home', style: AppTextStyles.title.copyWith(color: colors.textPrimary)),
        actions: [
          IconButton(
            icon: const Icon(Icons.history_rounded),
            tooltip: 'History',
            onPressed: () => context.push('/history'),
          ),
          IconButton(
            icon: const Icon(Icons.settings_outlined),
            tooltip: 'Settings',
            onPressed: () => context.push('/settings'),
          ),
        ],
      ),
      body: RefreshIndicator(
        color: colors.accent,
        backgroundColor: colors.bgSurface,
        onRefresh: () async {
          final notice = await ref.read(squadNotifierProvider.notifier).refreshSquad(force: true);
          if (notice != null && context.mounted) {
            ScaffoldMessenger.of(context).showSnackBar(
              SnackBar(
                content: Text(notice),
                duration: const Duration(seconds: 2),
                backgroundColor: AppTokens.bgElevated,
              ),
            );
          }
        },
        child: ListView(
          padding: const EdgeInsets.all(AppTokens.screenGutter),
          children: [
            // Updating indicator under AppBar while pull-to-refresh or startup sync runs (§8.7)
            if (squadState.isLoading) ...[
              Padding(
                padding: const EdgeInsets.only(bottom: AppTokens.space12),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    LinearProgressIndicator(
                      minHeight: 2.0,
                      color: colors.accent,
                      backgroundColor: colors.borderSubtle,
                    ),
                    const SizedBox(height: AppTokens.space4),
                    Text(
                      'Updating…',
                      style: AppTextStyles.caption.copyWith(color: colors.textSecondary),
                    ),
                  ],
                ),
              ),
            ],
            // Sync failure banner so refresh errors are never silent
            if (squadState.step == SquadLoadingStep.failed &&
                squadState.errorMessage != null) ...[
              Container(
                margin: const EdgeInsets.only(bottom: AppTokens.space16),
                padding: const EdgeInsets.all(AppTokens.space12),
                decoration: BoxDecoration(
                  color: AppTokens.statusError.withValues(alpha: 0.12),
                  borderRadius: BorderRadius.circular(AppTokens.radiusCard),
                  border: Border.all(color: AppTokens.statusError.withValues(alpha: 0.4)),
                ),
                child: Row(
                  children: [
                    const Icon(Icons.error_outline, color: AppTokens.statusError, size: 20),
                    const SizedBox(width: AppTokens.space8),
                    Expanded(
                      child: Text(
                        'Refresh failed: ${squadState.errorMessage}',
                        style: AppTextStyles.caption.copyWith(color: AppTokens.statusError),
                      ),
                    ),
                    TextButton(
                      onPressed: () =>
                          ref.read(squadNotifierProvider.notifier).refreshSquad(force: true),
                      child: const Text('Retry'),
                    ),
                  ],
                ),
              ),
            ],

            // Unconfirmed prices banner if any need confirming
            if (squadState.unconfirmedCount > 0) ...[
              GestureDetector(
                onTap: () => context.push('/squad/prices'),
                child: Container(
                  margin: const EdgeInsets.only(bottom: AppTokens.space16),
                  padding: const EdgeInsets.all(AppTokens.space12),
                  decoration: BoxDecoration(
                    color: AppTokens.statusDoubtful.withValues(alpha: 0.12),
                    borderRadius: BorderRadius.circular(AppTokens.radiusCard),
                    border: Border.all(color: AppTokens.statusDoubtful.withValues(alpha: 0.4)),
                  ),
                  child: Row(
                    children: [
                      const Icon(Icons.info_outline, color: AppTokens.statusDoubtful, size: 20),
                      const SizedBox(width: AppTokens.space8),
                      Expanded(
                        child: Text(
                          '${squadState.unconfirmedCount} player prices need confirmation.',
                          style: AppTextStyles.caption.copyWith(color: AppTokens.statusDoubtful),
                        ),
                      ),
                      const Icon(Icons.chevron_right, color: AppTokens.statusDoubtful, size: 20),
                    ],
                  ),
                ),
              ),
            ],

            // 1. Hero Deadline Tile (2x2 Bento per §8.7)
            Container(
              padding: const EdgeInsets.all(AppTokens.space16),
              decoration: BoxDecoration(
                color: colors.bgSurface,
                borderRadius: BorderRadius.circular(AppTokens.radiusCard),
                border: Border.all(color: colors.borderSubtle),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                    children: [
                      Text(
                        nextGw != null ? nextGw.name : 'Next deadline',
                        style: AppTextStyles.label.copyWith(color: colors.textSecondary),
                      ),
                      if (deadlineDateStr.isNotEmpty)
                        Text(
                          deadlineDateStr,
                          style: AppTextStyles.caption.copyWith(color: colors.textSecondary),
                        ),
                    ],
                  ),
                  const SizedBox(height: AppTokens.space12),
                  FittedBox(
                    fit: BoxFit.scaleDown,
                    alignment: Alignment.centerLeft,
                    child: Text(
                      countdownStr,
                      style: isDeadlinePassed
                          ? AppTextStyles.title.copyWith(color: colors.textSecondary)
                          : AppTextStyles.heroNumeral.copyWith(color: colors.accent),
                    ),
                  ),
                  const SizedBox(height: AppTokens.space12),
                  Align(
                    alignment: Alignment.centerRight,
                    child: FreshnessLabel(
                      lastUpdated: squadState.lastSyncTime ?? DateTime.now(),
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(height: AppTokens.space16),

            // 2. Summary row of 3 StatTiles: Squad value, Bank, Free transfers
            Row(
              children: [
                Expanded(
                  child: StatTile(
                    label: 'Squad value',
                    value: AppFormatters.formatMoneyTenths(effectiveSquadValue),
                  ),
                ),
                const SizedBox(width: AppTokens.space8),
                Expanded(
                  child: StatTile(
                    label: 'In bank',
                    value: AppFormatters.formatMoneyTenths(squadState.bankTenths),
                  ),
                ),
                const SizedBox(width: AppTokens.space8),
                Expanded(
                  child: StatTile(
                    label: 'Transfers',
                    value: '${squadState.freeTransfers}',
                  ),
                ),
              ],
            ),
            const SizedBox(height: AppTokens.space16),

            // 3. Projection Tile (2x1 Bento per §8.7)
            Container(
              padding: const EdgeInsets.all(AppTokens.space16),
              decoration: BoxDecoration(
                color: colors.bgSurface,
                borderRadius: BorderRadius.circular(AppTokens.radiusCard),
                border: Border.all(color: colors.borderSubtle),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    'Projected total',
                    style: AppTextStyles.label.copyWith(color: colors.textSecondary),
                  ),
                  const SizedBox(height: AppTokens.space8),
                  FittedBox(
                    fit: BoxFit.scaleDown,
                    alignment: Alignment.centerLeft,
                    child: Text(
                      projectedText,
                      style: AppTextStyles.heroNumeral.copyWith(
                        fontSize: 40,
                        height: 44 / 40,
                        color: colors.textPrimary,
                      ),
                    ),
                  ),
                  const SizedBox(height: AppTokens.space16),
                  AppButton(
                    label: 'View lineup',
                    onPressed: () => context.push('/lineup'),
                  ),
                ],
              ),
            ),
            const SizedBox(height: AppTokens.space16),

            // 4. Quick Actions (aligned to 3-column grid above)
            Row(
              children: [
                Expanded(
                  child: _QuickActionTile(
                    icon: Icons.groups_outlined,
                    label: 'Squad',
                    onTap: () => context.go('/squad'),
                  ),
                ),
                const SizedBox(width: AppTokens.space8),
                Expanded(
                  child: _QuickActionTile(
                    icon: Icons.history_rounded,
                    label: 'History',
                    onTap: () => context.push('/history'),
                  ),
                ),
                const SizedBox(width: AppTokens.space8),
                Expanded(
                  child: _QuickActionTile(
                    icon: Icons.payments_outlined,
                    label: 'Prices',
                    onTap: () => context.push('/squad/prices'),
                  ),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  static String _monthName(int month) {
    const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    return (month >= 1 && month <= 12) ? months[month - 1] : '';
  }
}

class _QuickActionTile extends StatelessWidget {
  final IconData icon;
  final String label;
  final VoidCallback onTap;

  const _QuickActionTile({
    required this.icon,
    required this.label,
    required this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return Material(
      color: colors.bgSurface,
      borderRadius: BorderRadius.circular(AppTokens.radiusCard),
      child: InkWell(
        onTap: onTap,
        borderRadius: BorderRadius.circular(AppTokens.radiusCard),
        child: Container(
          padding: const EdgeInsets.symmetric(
            horizontal: AppTokens.space8,
            vertical: AppTokens.space12,
          ),
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(AppTokens.radiusCard),
            border: Border.all(color: colors.borderSubtle),
          ),
          child: Row(
            mainAxisAlignment: MainAxisAlignment.center,
            children: [
              Icon(icon, size: 16, color: colors.textSecondary),
              const SizedBox(width: AppTokens.space8),
              Flexible(
                child: Text(
                  label,
                  style: AppTextStyles.label.copyWith(color: colors.textPrimary),
                  overflow: TextOverflow.ellipsis,
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
