package com.example.myapplication

import android.animation.ValueAnimator
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.Rect
import android.graphics.RectF
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.TextView
import androidx.activity.OnBackPressedCallback
import androidx.annotation.IdRes
import androidx.annotation.StringRes
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.doOnLayout
import com.google.android.material.button.MaterialButton
import kotlin.math.min
import kotlin.math.roundToInt

internal class DashboardTour(
    private val activity: AppCompatActivity,
    private val dashboard: ViewGroup,
    initialStep: Int,
    private val onFinished: () -> Unit
) : FrameLayout(activity) {

    private data class Step(
        @param:IdRes val target: Int?,
        @param:StringRes val title: Int,
        @param:StringRes val body: Int
    )

    private val steps = listOf(
        Step(null, R.string.tour_overview_title, R.string.tour_overview_body),
        Step(R.id.credentialHeader, R.string.tour_credentials_title, R.string.tour_credentials_body),
        Step(R.id.btnDiscoverClasses, R.string.btn_discover_classes, R.string.tour_discover_body),
        Step(R.id.btnManageClasses, R.string.btn_manage_classes, R.string.tour_manage_body),
        Step(R.id.btnGoToClass, R.string.home_join_action, R.string.tour_join_body),
        Step(R.id.switchAutoJoinMicrophone, R.string.tour_audio_mode_title, R.string.tour_audio_mode_body),
        Step(R.id.sliderClassVolume, R.string.class_volume, R.string.tour_volume_body),
        Step(R.id.btnExit, R.string.tour_exit_title, R.string.tour_exit_body)
    )

    var stepIndex = initialStep.coerceIn(steps.indices)
        private set

    private val card = LayoutInflater.from(activity).inflate(R.layout.dashboard_tour_card, this, false)
    private val title = card.findViewById<TextView>(R.id.tourTitle)
    private val body = card.findViewById<TextView>(R.id.tourBody)
    private val next = card.findViewById<MaterialButton>(R.id.tourNext)
    private val previous = card.findViewById<MaterialButton>(R.id.tourPrevious)
    private val shade = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = 0xC2000000.toInt() }
    private val outline = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.WHITE
        style = Paint.Style.STROKE
        strokeWidth = dp(2).toFloat()
    }
    private val path = Path()
    private val spotlight = RectF()
    private val destination = RectF()
    private var spotlightAnimation: ValueAnimator? = null
    private val origin = IntArray(2)
    private val targetPosition = IntArray(2)
    private val previousAccessibility = dashboard.importantForAccessibility
    private val previousFocusability = dashboard.descendantFocusability
    private val back = object : OnBackPressedCallback(true) {
        override fun handleOnBackPressed() {
            if (stepIndex == 0) finishTour() else showPreviousStep()
        }
    }

    init {
        setWillNotDraw(false)
        isClickable = true
        isFocusableInTouchMode = true
        addView(card, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT, Gravity.TOP or Gravity.CENTER_HORIZONTAL))
        card.findViewById<View>(R.id.tourSkip).setOnClickListener { finishTour() }
        previous.setOnClickListener { showPreviousStep() }
        next.setOnClickListener {
            if (stepIndex == steps.lastIndex) finishTour()
            else {
                stepIndex++
                showStep()
            }
        }
        dashboard.importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS
        dashboard.descendantFocusability = FOCUS_BLOCK_DESCENDANTS
        activity.onBackPressedDispatcher.addCallback(activity, back)
        showStep()
    }

    private fun showStep() {
        val step = steps[stepIndex]
        title.setText(step.title)
        body.setText(step.body)
        ViewCompat.setAccessibilityPaneTitle(this, context.getString(step.title))
        next.setText(if (stepIndex == steps.lastIndex) R.string.tour_done else R.string.tour_next)
        previous.isEnabled = stepIndex > 0
        doOnLayout {
            target()?.let { view ->
                if (view.requestRectangleOnScreen(Rect(0, 0, view.width, view.height), true)) {
                    post { requestLayout() }
                }
            }
        }
        requestLayout()
        card.animate().cancel()
        card.alpha = 0f
        card.animate().alpha(1f).setDuration(180).start()
        next.requestFocus()
    }

    private fun showPreviousStep() {
        stepIndex--
        showStep()
    }

    private fun target(): View? = steps[stepIndex].target?.let { dashboard.findViewById(it) }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val available = (MeasureSpec.getSize(widthMeasureSpec) - dp(32)).coerceAtLeast(0)
        card.layoutParams.width = min(available, dp(420))
        super.onMeasure(widthMeasureSpec, heightMeasureSpec)
    }

    override fun onLayout(changed: Boolean, left: Int, top: Int, right: Int, bottom: Int) {
        super.onLayout(changed, left, top, right, bottom)
        val insets = ViewCompat.getRootWindowInsets(this)?.getInsets(
            WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout()
        )
        getLocationInWindow(origin)
        val margin = dp(16)
        val safeTop = ((insets?.top ?: 0) - origin[1]).coerceAtLeast(0) + margin
        val safeBottom = height - (insets?.bottom ?: 0) - margin
        val bottomForCard = (safeBottom - card.height).coerceAtLeast(safeTop)
        val bounds = RectF()
        target()?.takeIf { it.isLaidOut && it.isShown }?.let { view ->
            view.getLocationInWindow(targetPosition)
            val x = targetPosition[0] - origin[0]
            val y = targetPosition[1] - origin[1]
            val padding = dp(4)
            bounds.set(
                (x - padding).coerceAtLeast(0).toFloat(),
                (y - padding).coerceAtLeast(safeTop - margin).toFloat(),
                (x + view.width + padding).coerceAtMost(width).toFloat(),
                (y + view.height + padding).coerceAtMost(safeBottom + margin).toFloat()
            )
        }

        val cardTop = if (bounds.isEmpty) (safeTop + bottomForCard) / 2 else {
            val below = bounds.bottom.roundToInt() + margin
            val above = bounds.top.roundToInt() - margin - card.height
            when {
                below <= bottomForCard -> below
                above >= safeTop -> above
                safeBottom - bounds.bottom >= bounds.top - safeTop -> bottomForCard
                else -> safeTop
            }
        }
        card.translationY = (cardTop.coerceIn(safeTop, bottomForCard) - card.top).toFloat()
        moveSpotlight(bounds)
    }

    private fun moveSpotlight(bounds: RectF) {
        if (bounds == destination) return
        destination.set(bounds)
        spotlightAnimation?.cancel()
        if (bounds.isEmpty || spotlight.isEmpty) {
            spotlight.set(bounds)
            invalidate()
            return
        }

        val start = RectF(spotlight)
        spotlightAnimation = ValueAnimator.ofFloat(0f, 1f).apply {
            duration = 220
            addUpdateListener { animation ->
                val progress = animation.animatedValue as Float
                spotlight.set(
                    start.left + (bounds.left - start.left) * progress,
                    start.top + (bounds.top - start.top) * progress,
                    start.right + (bounds.right - start.right) * progress,
                    start.bottom + (bounds.bottom - start.bottom) * progress
                )
                invalidate()
            }
            start()
        }
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val radius = dp(12).toFloat()
        path.rewind()
        path.fillType = Path.FillType.EVEN_ODD
        path.addRect(0f, 0f, width.toFloat(), height.toFloat(), Path.Direction.CW)
        if (!spotlight.isEmpty) path.addRoundRect(spotlight, radius, radius, Path.Direction.CW)
        canvas.drawPath(path, shade)
        if (!spotlight.isEmpty) canvas.drawRoundRect(spotlight, radius, radius, outline)
    }

    private fun finishTour() {
        (parent as? ViewGroup)?.removeView(this)
        onFinished()
    }

    override fun onDetachedFromWindow() {
        spotlightAnimation?.cancel()
        card.animate().cancel()
        back.remove()
        dashboard.importantForAccessibility = previousAccessibility
        dashboard.descendantFocusability = previousFocusability
        super.onDetachedFromWindow()
    }

    private fun dp(value: Int): Int = (value * resources.displayMetrics.density).roundToInt()
}
